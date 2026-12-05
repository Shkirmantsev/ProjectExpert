"""Private temporary task output with a cross-process lease."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
import shutil
import tempfile


def _reap(parent, prefix):
    from pi_platform.core.sync.project_lock import ProjectLock, ProjectLockError

    for previous in parent.glob(prefix + '*'):
        marker = previous / 'owner.lock'
        if previous.is_symlink() or marker.is_symlink() or not marker.is_file():
            continue
        try:
            with ProjectLock('owner', root=previous).acquire(timeout_seconds=0.001):
                pass
        except (OSError, ProjectLockError):
            continue
        # The namespace remains locked. Close the owner file before removal
        # because Windows cannot remove a directory with an open lock file.
        shutil.rmtree(previous, ignore_errors=True)


def reap_owned_job_directories(parent, prefix):
    from pi_platform.core.sync.project_lock import ProjectLock

    parent = Path(parent)
    if parent.is_symlink() or not parent.is_dir():
        return
    with ProjectLock('job-directories', root=parent).acquire():
        _reap(parent, prefix)


@contextmanager
def owned_job_directory(parent, prefix):
    from pi_platform.core.sync.project_lock import ProjectLock

    parent = Path(parent)
    if parent.is_symlink():
        raise ValueError('Linked temporary job directory')
    parent.mkdir(parents=True, exist_ok=True)
    job = None
    try:
        with ExitStack() as owner:
            with ProjectLock('job-directories', root=parent).acquire():
                _reap(parent, prefix)
                job = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
                owner.enter_context(ProjectLock('owner', root=job).acquire())
            yield job
    finally:
        if job is not None:
            shutil.rmtree(job, ignore_errors=True)
