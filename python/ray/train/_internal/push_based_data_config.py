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

from typing import TYPE_CHECKING, Dict, List, Literal, Optional, Sequence, Union

from ray.train._internal.data_config import DataConfig

if TYPE_CHECKING:
    from ray.data import DataIterator, Dataset, ExecutionOptions, NodeIdStr
    from ray.data.checkpoint.interfaces import DatasetCheckpointConfig


class PushBasedDataConfig(DataConfig):
    """Shard Train datasets via the push-based streaming split."""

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
        *,
        tensor_parallel_size: int = 1,
    ):
        """Construct a PushBasedDataConfig.

        Args:
            datasets_to_split: Same as :class:`~ray.train.DataConfig`.
            execution_options: Same as :class:`~ray.train.DataConfig`.
            enable_shard_locality: Same as :class:`~ray.train.DataConfig`.
            dataset_checkpoint_configs: Same as :class:`~ray.train.DataConfig`.
            tensor_parallel_size: Same as :class:`~ray.train.DataConfig`.
        """
        super().__init__(
            datasets_to_split=datasets_to_split,
            execution_options=execution_options,
            enable_shard_locality=enable_shard_locality,
            dataset_checkpoint_configs=dataset_checkpoint_configs,
            tensor_parallel_size=tensor_parallel_size,
        )

    def _streaming_split(
        self,
        ds: "Dataset",
        num_splits: int,
        locality_hints: Optional[List["NodeIdStr"]],
    ) -> Sequence["DataIterator"]:
        from ray.data._internal.iterator.push_split_iterator import (
            streaming_split_push_based,
        )

        return streaming_split_push_based(
            ds, num_splits, equal=True, locality_hints=locality_hints
        )
