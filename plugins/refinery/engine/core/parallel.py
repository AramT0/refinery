"""Runs calls that mostly wait, a few at a time."""

from concurrent.futures import ThreadPoolExecutor

def run_parallel(function, items, max_workers):
    """
    Calls function for every item, up to max_workers at a time, and
    returns the results in the order of items. LLM calls spend most of
    their time waiting, so a few at once make a project run much faster.
    The first exception raised by a call is raised again here.
    """

    items = list(items)

    if max_workers <= 1 or len(items) <= 1:
        return [function(item) for item in items]

    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as executor:
        return list(executor.map(function, items))
