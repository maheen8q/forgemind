from capacity import most_jobs


def test_kitchen():
    assert most_jobs(3, 3, 20) == 18


def test_clinic():
    assert most_jobs(4, 7, 120) == 68


def test_exact_fit():
    assert most_jobs(2, 5, 10) == 4
