"""APScheduler jobs, in Los Angeles time (02 'Jobs')."""

from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from . import log as logmod
from .jobs import run_job

log = logmod.get("hqgrowth.scheduler")
TZ = "America/Los_Angeles"


def _safe(name: str, **kw: object) -> None:
    try:
        run_job(name, **kw)  # type: ignore[arg-type]
    except Exception as e:  # the scheduler must keep running
        log.error("job %s crashed outside the runner: %s", name, type(e).__name__)


def build() -> BlockingScheduler:
    sch = BlockingScheduler(timezone=TZ, job_defaults={"coalesce": True, "max_instances": 1,
                                                        "misfire_grace_time": 300})
    sch.add_job(_safe, CronTrigger(hour=6, minute=0, timezone=TZ), args=["sync_catalog"], id="sync_catalog")
    sch.add_job(_safe, CronTrigger(minute=17, timezone=TZ), args=["sync_visits"], id="sync_visits")
    sch.add_job(_safe, CronTrigger(hour=3, minute=30, timezone=TZ), args=["sync_visits_full"], id="sync_visits_full")
    # plan runs daily at 08:30 and skips itself on days that are not send days (settings can change any time)
    sch.add_job(_safe, CronTrigger(hour=8, minute=30, timezone=TZ), args=["plan"], kwargs={"require_send_day": True},
                id="plan")
    # send ticks every 10 minutes inside 09:00-20:00; the job itself enforces SEND_DAYS / SEND_START / SEND_END
    sch.add_job(_safe, CronTrigger(hour="9-19", minute="*/10", timezone=TZ), args=["send"], id="send")
    sch.add_job(_safe, CronTrigger(minute=47, timezone=TZ), args=["track"], id="track")
    return sch


def main() -> None:
    logmod.setup()
    log.info("hq-growth scheduler starting")
    _safe("sync_catalog")  # at startup
    build().start()
