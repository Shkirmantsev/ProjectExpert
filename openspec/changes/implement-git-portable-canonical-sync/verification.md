
## Migration stabilization evidence

The publication fixture measures zero staged reads during submission and one
semantic verification in the worker. A fake-clock 750-second publication
succeeds with the default-length publication grant. A changed proposal after
submission fails before root publication. An injected staging failure removes
only its incomplete proposal. The budget fixture verifies the same production
reader rejects invalid operator configuration and accepts a 3072 MiB limit.
The reported multi-GiB workload remains a scale acceptance case.

A synthetic 24.1 MiB snapshot across 260 files was measured over three runs.
Median low-level record parsing and spooling took 0.459 s. The warm streaming
checksum pass took 0.078 s. This isolates verification work and does not
measure the full embedding or indexing pipeline on the production corpus.
