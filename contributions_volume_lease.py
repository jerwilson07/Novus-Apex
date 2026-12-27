"""Shared CP ledger maintenance fence; never replace or unlink the lock file."""
import asyncio
import os
from contextlib import contextmanager
from pathlib import Path

class VolumeLease:
    """Prevent overlapping recovery workers using the same persistent volume."""
    def __init__(self,path):
        import fcntl
        self.fd=None
        fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise
        self.fd=fd

    def close(self):
        if self.fd is not None:
            fd,self.fd=self.fd,None
            os.close(fd)

@contextmanager
def ledger_lease(directory):
    """The same stable lock used by normal recovery and migration workers."""
    lease=VolumeLease(Path(directory)/"review-runtime.lock")
    try:
        yield
    finally:
        lease.close()

async def finish_thread(func,*args,**kwargs):
    """Keep the calling maintenance fence held until a started thread exits.

    Cancellation cannot stop a SQLite operation in a worker thread. Drain it
    before propagating cancellation, including repeated cancellation requests.
    """
    task=asyncio.create_task(asyncio.to_thread(func,*args,**kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if task.done() and not task.cancelled():
            task.exception()
        raise
