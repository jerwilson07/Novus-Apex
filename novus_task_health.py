"""Minimal local health telemetry for recurring Novus tasks.

This module never reads member data, sends Discord messages, or restarts tasks.
"""
import asyncio
import logging

log = logging.getLogger("novus.health")

def task_state(task):
    if task is None:
        return "not_started"
    if not task.done():
        return "running"
    if task.cancelled():
        return "cancelled"
    return "failed" if task.exception() is not None else "finished"

def loop_state(loop):
    if loop is None:
        return "not_started"
    if loop.is_running():
        return "running"
    return "failed" if loop.failed() else "stopped"

async def monitor_health(bot, service, snapshot):
    """Report state transitions only; never expose exceptions or raw records."""
    await bot.wait_until_ready()
    previous = None
    while not bot.is_closed():
        try:
            states = snapshot()
            if states != previous:
                log.info("Novus scheduler health service=%s states=%s", service, states)
                previous = states
        except Exception:
            log.exception("Novus scheduler health check failed service=%s", service)
        await asyncio.sleep(900)
