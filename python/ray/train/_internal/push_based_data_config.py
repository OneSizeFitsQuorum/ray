"""DataConfig variant that shards datasets with the push-based split.

Drop-in replacement for :class:`ray.train.DataConfig`::

    trainer = TorchTrainer(
        ...,
        datasets={"train": ds},
        dataset_config=PushBasedDataConfig(),
    )

Split datasets are served by a ``PushSplitCoordinator`` that pushes blocks
to each train worker (see
``ray/data/_internal/iterator/push_split_iterator.py``). Each returned
``PushBasedDataIterator`` registers its train worker with the coordinator on
first iteration; deliveries arrive through the ``PushSplitReceiverMixin``
methods that ``RayTrainWorker`` mixes in.
"""

from typing import TYPE_CHECKING, Dict, List, Literal, Optional, Union

from ray.actor import ActorHandle
from ray.train._internal.data_config import DataConfig, _configure_dataset_shards

if TYPE_CHECKING:
    from ray.data import DataIterator, Dataset, ExecutionOptions, NodeIdStr
    from ray.data.checkpoint.interfaces import DatasetCheckpointConfig


class PushBasedDataConfig(DataConfig):
    """Shard Train datasets via the push-based streaming split."""

    _equal: bool = True

    def __init__(
        self,
        datasets_to_split: Union[Literal["all"], List[str]] = "all",
        execution_options: Optional[
            Union["ExecutionOptions", Dict[str, "ExecutionOptions"]]
        ] = None,
        enable_shard_locality: bool = True,
        dataset_checkpoint_configs: Optional[
            Dict[str, "DatasetCheckpointConfig"]
        ] = None,
        equal: bool = True,
        *,
        consumers_per_split: int = 1,
    ):
        """Construct a PushBasedDataConfig.

        Args:
            datasets_to_split: Same as :class:`~ray.train.DataConfig`.
            execution_options: Same as :class:`~ray.train.DataConfig`.
            enable_shard_locality: Same as :class:`~ray.train.DataConfig`.
            dataset_checkpoint_configs: Same as :class:`~ray.train.DataConfig`.
            equal: Whether every train worker gets the same number of rows.
                An equal split slices a few blocks at the end of each epoch in
                tasks Ray Data lineage reconstruction doesn't track, so losing
                one of those fails the dataset. With
                ``equal=False``, workers can get different numbers of batches,
                so a training loop that runs collectives every step must stop
                every worker at the same batch count.
            consumers_per_split: Same as :class:`~ray.train.DataConfig`.
        """
        super().__init__(
            datasets_to_split=datasets_to_split,
            execution_options=execution_options,
            enable_shard_locality=enable_shard_locality,
            dataset_checkpoint_configs=dataset_checkpoint_configs,
            consumers_per_split=consumers_per_split,
        )
        self._equal = equal

    def configure(
        self,
        datasets: Dict[str, "Dataset"],
        world_size: int,
        worker_handles: Optional[List[ActorHandle]],
        worker_node_ids: Optional[List["NodeIdStr"]],
        **kwargs,
    ) -> List[Dict[str, "DataIterator"]]:
        from ray.data._internal.iterator.push_split_iterator import (
            streaming_split_push_based,
        )

        return _configure_dataset_shards(
            self,
            datasets,
            world_size,
            worker_node_ids,
            streaming_split_push_based,
            equal=self._equal,
        )
