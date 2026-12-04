"""Run with Ray Data, Ray Train and CPU PyTorch installed."""

import torch
import torch.distributed as dist

import ray
from ray import train
from ray.train.torch import TorchTrainer


def group_batches(group, batch_size, prefetch_batches=1):
    """Broadcast one column of int64 input on an existing Gloo process group."""
    leader = dist.get_global_rank(group, 0)
    is_leader = dist.get_rank() == leader
    if is_leader:
        shard = train.get_dataset_shard("train")
        batches = iter(
            shard.iter_torch_batches(
                batch_size=batch_size, prefetch_batches=prefetch_batches, device="cpu"
            )
        )

    length = torch.empty(1, dtype=torch.int64)
    while True:
        if is_leader:
            batch = next(batches, None)
            length[0] = 0 if batch is None else len(batch["id"])
        dist.broadcast(length, src=leader, group=group)
        if length.item() == 0:
            return
        ids = (
            batch["id"] if is_leader else torch.empty(length.item(), dtype=torch.int64)
        )
        dist.broadcast(ids, src=leader, group=group)
        yield ids


def train_loop(config):
    group, _ = dist.new_subgroups(group_size=config["tp_size"])
    for _ in range(2):
        steps = []
        for x in group_batches(group, batch_size=3):
            # Each rank owns one column of the weight vector [2, 3].
            partial = 2 * x if dist.get_rank(group) == 0 else 3 * (x + 1)
            dist.all_reduce(partial, group=group)
            torch.testing.assert_close(partial, 5 * x + 3)
            steps.append(len(x))
        assert steps == [3] * 5 + [2]


if __name__ == "__main__":
    ray.init(num_cpus=8)
    try:
        trainer = TorchTrainer(
            train_loop,
            train_loop_config={"tp_size": 2},
            datasets={"train": ray.data.range(34, override_num_blocks=4)},
            dataset_config=train.DataConfig(tensor_parallel_size=2),
            scaling_config=train.ScalingConfig(num_workers=4, use_gpu=False),
        )
        trainer.fit()
        print("Both groups completed six steps per epoch.")
    finally:
        ray.shutdown()
