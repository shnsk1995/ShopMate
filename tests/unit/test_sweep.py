import pytest

from scripts import sweep as sw


def scope(owner="hari"):
    return sw.Scope("shopmate", owner, "us-east-2", "111122223333")


@pytest.mark.parametrize("owner", ["hari-x", "Hari", "ab", "x" * 13, "", "ha ri", "1abc"])
def test_unsafe_owner_names_are_refused(owner):
    with pytest.raises(SystemExit):
        scope(owner)


def test_matching_is_exact_so_one_student_never_matches_another():
    s = scope("hari")
    assert s.mine("shopmate-hari-tools") and s.mine("shopmate_hari_orders-AbC123") and s.mine("/aws/lambda/shopmate-hari-api") is False
    assert not s.mine("shopmate-harik-tools") and not s.mine("shopmate-hari") and not s.mine("othershopmate-hari-x") and not s.mine(None)
    assert not s.mine("shopmate_harik_orders-x")


class Fake:
    def __init__(self, kind, name, deletable=True, gone_after=1):
        self.kind, self.name, self.deletable, self.gone_after, self.calls = kind, name, deletable, gone_after, 0
        self.exists = True

    def found(self):
        return [sw.Found(self.kind, self.name, self.delete if self.deletable else None)] if self.exists else []

    def delete(self):
        self.calls += 1
        if self.calls >= self.gone_after:
            self.exists = False


def run(fakes, delete=True, wait=60, pause=0.0):
    return sw.run(scope(), delete, wait, scanners=[lambda s, fs=fakes: (f for fk in fs for f in fk.found())], pause=pause)


def test_report_mode_fails_when_anything_exists_and_never_deletes():
    f = Fake("secret", "x")
    assert run([f], delete=False) == 1 and f.calls == 0


def test_clean_account_passes():
    assert run([]) == 0


def test_delete_retries_until_clean():
    slow = Fake("agentcore-runtime", "rt", gone_after=3)  # asynchronous deletes need several rounds
    assert run([slow]) == 0 and slow.calls == 3


def test_resource_that_cannot_be_deleted_keeps_the_sweep_failing():
    assert run([Fake("cloudfront-distribution", "E1", deletable=False)], wait=0) == 1


def test_a_broken_scanner_never_reads_as_clean():
    def broken(s):
        raise RuntimeError("AccessDenied")
        yield

    assert sw.run(scope(), False, 0, scanners=[broken], pause=0.0) == 1
