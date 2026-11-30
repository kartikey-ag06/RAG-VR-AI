"""backend/migrate.py - the deploy pipeline's migration step (python migrate.py, before the new version starts)."""
import migrate


def test_no_database_is_a_no_op(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_DIRECT", raising=False)
    assert migrate.main() == 0
    assert "nothing to migrate" in capsys.readouterr().out


def test_vr_rag_no_db_wins(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL_DIRECT", "postgresql://u:secret@127.0.0.1:1/db?sslmode=require")
    monkeypatch.setenv("VR_RAG_NO_DB", "1")
    assert migrate.main() == 0


def test_failure_exits_non_zero_without_leaking_the_password(monkeypatch, capsys):
    monkeypatch.delenv("VR_RAG_NO_DB", raising=False)
    monkeypatch.setenv("DATABASE_URL_DIRECT", "postgresql://u:s3cretpw@127.0.0.1:1/db?sslmode=disable&connect_timeout=2")
    assert migrate.main() == 1
    out = capsys.readouterr()
    assert "FAILED" in out.err and "s3cretpw" not in out.err + out.out
