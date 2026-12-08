"""Run with Ray Data, Ray Train and CPU PyTorch installed."""

import torch
import torch.distributed as dist

import ray
from ray import train
from ray.train.torch import TorchTrainer


def train_loop(config):
    group, _ = dist.new_subgroups(group_size=config["tp_size"])
    batches = train.get_dataset_shard("train").iter_torch_batches(batch_size=3)
    for _ in range(2):
        steps = []
        for batch in batches:
            x = batch["id"]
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
            dataset_config=train.DataConfig(consumers_per_split=2),
            scaling_config=train.ScalingConfig(num_workers=4, use_gpu=False),
        )
        trainer.fit()
        print("Both groups completed six steps per epoch.")
    finally:
        ray.shutdown()
