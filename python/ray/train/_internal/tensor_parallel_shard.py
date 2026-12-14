from typing import TYPE_CHECKING

from ray.data.iterator import DataIterator, _IterableFromIterator

if TYPE_CHECKING:
    import torch.distributed as dist


class _TensorParallelShard(DataIterator):
    """A Train shard read once and broadcast to consecutive PyTorch ranks."""

    def __init__(self, reader: DataIterator, group_size: int):
        self.reader = reader
        self._size = group_size
        self._group: "dist.ProcessGroup | None" = None

    def stats(self):
        return self.reader.stats()

    def schema(self):
        return self.reader.schema()

    def get_context(self):
        return self.reader.get_context()

    def _to_ref_bundle_iterator(self):
        raise NotImplementedError(
            "Use iter_torch_batches() with consumers_per_split > 1"
        )

    def iter_torch_batches(self, *, device="auto", **kwargs):
        return _IterableFromIterator(lambda: self._broadcast_batches(device, kwargs))

    def _get_or_create_group(self, leader: int) -> "dist.ProcessGroup":
        import torch.distributed as dist

        # Reuse the group across epochs. Train tears down all groups when it
        # destroys the default process group on worker shutdown.
        if self._group is None:
            if self._size == dist.get_world_size():
                self._group = dist.group.WORLD
            else:
                self._group = dist.new_group(
                    list(range(leader, leader + self._size)),
                    use_local_synchronization=True,
                )
        return self._group

    def _leader_batches(self, device, kwargs):
        import torch

        # Keep setup and collation inside the generator so the first next()
        # can report setup errors to followers through the same header.
        for batch in self.reader.iter_torch_batches(device=device, **kwargs):
            if not isinstance(batch, dict) or not all(
                isinstance(t, torch.Tensor) and t.layout == torch.strided
                for t in batch.values()
            ):
                raise TypeError("TP batches must be dictionaries of dense tensors")
            yield {key: t.contiguous() for key, t in batch.items()}

    def _broadcast_batch(self, source, leader, group, device, pin_memory):
        """Send tensor metadata, EOF (None), or an error before any tensor data."""
        import torch
        import torch.distributed as dist

        batch = None
        header = [None]
        if source is not None:
            try:
                batch = next(source, None)
                if batch is not None:
                    header[0] = [(k, t.shape, t.dtype) for k, t in batch.items()]
            except Exception as exc:
                # Don't pickle arbitrary exceptions or their tracebacks.
                message = f"TP leader {leader} failed: {type(exc).__name__}: {exc}"
                dist.broadcast_object_list(
                    [message], src=leader, group=group, device=device
                )
                raise
        dist.broadcast_object_list(header, src=leader, group=group, device=device)
        if header[0] is None:
            return None
        if isinstance(header[0], str):
            raise RuntimeError(header[0])

        result = {}
        for key, shape, dtype in header[0]:
            tensor = (
                batch[key]
                if batch is not None
                else torch.empty(
                    shape, dtype=dtype, device=device, pin_memory=pin_memory
                )
            )
            dist.broadcast(tensor, src=leader, group=group)
            result[key] = tensor
        return result

    def _broadcast_batches(self, device, kwargs):
        import torch
        import torch.distributed as dist

        from ray.train.torch import get_device

        if not dist.is_initialized():
            raise RuntimeError(
                "consumers_per_split > 1 requires a PyTorch process group"
            )
        device = get_device() if device == "auto" else torch.device(device)
        rank = dist.get_rank()
        leader = rank - rank % self._size
        group = self._get_or_create_group(leader)
        source = self._leader_batches(device, kwargs) if rank == leader else None
        pin_memory = device.type == "cpu" and kwargs.get("pin_memory", False)
        try:
            while True:
                batch = self._broadcast_batch(source, leader, group, device, pin_memory)
                if batch is None:
                    return
                yield batch
        finally:
            if source is not None:
                source.close()
