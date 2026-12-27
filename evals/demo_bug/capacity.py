import math


def most_jobs(workers, minutes_per_job, window_minutes):
    """Whole jobs that fit when each worker does one at a time."""
    return math.ceil(workers * window_minutes / minutes_per_job)
