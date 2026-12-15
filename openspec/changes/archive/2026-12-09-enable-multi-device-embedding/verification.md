## Automated verification

The feature tests verify repeated minimum-duration samples, selection of a
faster pair when three routes lose, ordered dispatch, failover, cheap small
updates, UI labels and preservation of the launcher's measured primary.
Bash and PowerShell 7 fixtures exercise Linux CUDA + integrated Vulkan and
Windows container CUDA + native Vulkan wiring. The native Windows fixture
runs against a controlled Docker boundary.

## Physical release acceptance

Run the idle pool benchmark, then index a representative corpus on a Linux
CUDA/Vulkan host and on Windows through Rancher Desktop or Docker Desktop.
Confirm a throughput gain against the fastest standalone route, independent
work on all selected devices, comparable retrieval and preserved MCP
availability when a worker disappears. This physical acceptance requires
hardware and was not run on the implementation host.
