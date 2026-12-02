from run import supported_python


def test_supported_python_range_is_clear_and_bounded():
    assert supported_python((3, 11, 0))
    assert supported_python((3, 12, 10))
    assert not supported_python((3, 10, 14))
    assert not supported_python((3, 13, 0))
