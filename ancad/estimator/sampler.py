import itertools

import numpy as np
from numpy.typing import NDArray

from torch.utils.data import Sampler


class BalancedBenchmarkSampler(Sampler):
    def __init__(self, bench_indices: list[int] | NDArray[np.int_]):
        """
        Args:
            bench_indices (list or np.array): A 1D array where each element 
                is the benchmark index for the corresponding instance.
        """
        self.bench_indices = np.array(bench_indices)
        self.unique_benches = np.unique(self.bench_indices)
        self.n_benches = len(self.unique_benches)
        
        self.indices_per_bench = {
            b: np.where(self.bench_indices == b)[0].tolist()
            for b in self.unique_benches
        }
        
        # Find the largest benchmark to define the epoch length
        self.max_size = max(
            len(idx) for idx in self.indices_per_bench.values()
        )
        self.total_samples = self.max_size * self.n_benches

    def __iter__(self):
        iterators = {}
        for b, indices in self.indices_per_bench.items():
            np.random.shuffle(indices)
            iterators[b] = itertools.cycle(indices)
            
        round_robin_benches = itertools.cycle(self.unique_benches)
        for _ in range(self.total_samples):
            current = next(round_robin_benches)
            yield next(iterators[current])

    def __len__(self):
        return self.total_samples
    