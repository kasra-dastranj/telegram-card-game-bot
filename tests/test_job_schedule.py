from unittest.mock import Mock, call

from bot.main import MAINTENANCE_TIMEZONE, PANEL_TIMEOUT, schedule_maintenance_jobs


def test_interactive_panels_expire_after_one_minute():
    assert PANEL_TIMEOUT == 60


def test_maintenance_jobs_do_not_run_daily_or_weekly_tasks_on_startup():
    job_queue = Mock()
    bot = Mock()

    schedule_maintenance_jobs(job_queue, bot)

    assert job_queue.run_repeating.call_args_list == [
        call(bot.cleanup_task, interval=3600, first=10, name="hourly-cleanup"),
        call(bot.progression_settlement_task, interval=300, first=30, name="progression-settlement"),
        call(bot.trait_vocabulary_task, interval=10, first=1, name='trait-vocabulary',
             job_kwargs={'max_instances': 1, 'coalesce': True}),
        call(bot.progress_notifications_task, interval=10, first=10, name='progress-notifications',
             job_kwargs={'max_instances': 1, 'coalesce': True}),
        call(bot.level_notifications_task, interval=15, first=15, name="level-notifications"),
        call(bot.custom_card_notifications_task, interval=15, first=15, name="custom-card-notifications"),
        call(bot.broadcast_delivery_task, interval=0.5, first=5, name="broadcast-delivery",job_kwargs={'max_instances':1,'coalesce':True}),
        call(bot.group_attacks_task, interval=30, first=45, name="group-attacks"),
        call(bot.easter_egg_delivery_task, interval=20, first=20, name="easter-egg-delivery"),
    ]

    daily_calls = job_queue.run_daily.call_args_list
    assert len(daily_calls) == 4

    midnight, reset_call, decay_call, weekly_call = daily_calls
    assert midnight.args == (bot.progression_settlement_task,)
    assert midnight.kwargs['time'].hour == midnight.kwargs['time'].minute == 0
    assert midnight.kwargs['time'].tzinfo is MAINTENANCE_TIMEZONE
    assert reset_call.args == (bot.reset_lives_task,)
    assert reset_call.kwargs["time"].hour == 0
    assert reset_call.kwargs["time"].minute == 5
    assert reset_call.kwargs["time"].tzinfo is MAINTENANCE_TIMEZONE
    assert "first" not in reset_call.kwargs

    assert decay_call.args == (bot.tier_decay_task,)
    assert decay_call.kwargs["time"].hour == 0
    assert decay_call.kwargs["time"].minute == 10
    assert "first" not in decay_call.kwargs

    assert weekly_call.args == (bot.weekly_leaderboard_task,)
    assert weekly_call.kwargs["time"].hour == 0
    assert weekly_call.kwargs["time"].minute == 15
    assert weekly_call.kwargs["days"] == (1,)
    assert "first" not in weekly_call.kwargs
