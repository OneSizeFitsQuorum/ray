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
        if self._group is None:
            if self._size == dist.get_world_size():
                self._group = dist.group.WORLD
            else:
                self._group = dist.new_group(
                    list(range(leader, leader + self._size)),
                    use_local_synchronization=True,
                )
        group = self._group

        source = None
        if rank == leader:
            source = iter(self.reader.iter_torch_batches(device=device, **kwargs))
        end = object()
        try:
            while True:
                batch = next(source, end) if source is not None else end
                header = [None]
                if batch is not end:
                    if not isinstance(batch, dict) or not all(
                        isinstance(t, torch.Tensor) and t.layout == torch.strided
                        for t in batch.values()
                    ):
                        header[0] = "TP batches must be dictionaries of dense tensors"
                    else:
                        header[0] = [
                            (key, t.shape, t.dtype) for key, t in batch.items()
                        ]
                dist.broadcast_object_list(
                    header, src=leader, group=group, device=device
                )
                if header[0] is None:
                    return
                if isinstance(header[0], str):
                    raise TypeError(header[0])
                result = {}
                for key, shape, dtype in header[0]:
                    tensor = (
                        batch[key].contiguous()
                        if rank == leader
                        else torch.empty(
                            shape,
                            dtype=dtype,
                            device=device,
                            pin_memory=device.type == "cpu"
                            and kwargs.get("pin_memory", False),
                        )
                    )
                    dist.broadcast(tensor, src=leader, group=group)
                    result[key] = tensor
                yield result
        finally:
            if source is not None:
                source.close()
