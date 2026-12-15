from io import BytesIO
from datetime import datetime, timezone
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from psycopg.conninfo import conninfo_to_dict

import morning_native as host
import research_journal

URL = "postgresql://limited:secret@db.invalid/test"
ORIGIN = "chrome-extension://"+"a"*32+"/"
OK = dict(ok=True, eligible=True, session="2026-12-15", received=["SPX"])
STATUS = {"action":"status"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(dict(name=host.NAME,type="stdio",allowed_origins=[ORIGIN])))
    monkeypatch.setattr(host,"MANIFEST",path)
    monkeypatch.setattr(host,"ROOT",tmp_path)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    monkeypatch.setenv(host.KEY,URL)
    monkeypatch.setattr(host,"_check_login",Mock())
    capture = SimpleNamespace(status=Mock(return_value=OK),submit=Mock(return_value=OK))
    monkeypatch.setitem(sys.modules,"morning_capture",capture)
    mock = Mock()
    monkeypatch.setattr(research_journal,"Journal",mock)
    return mock, capture


def frame(value):
    data = json.dumps(value).encode()
    return host.HEADER.pack(len(data)) + data


def run(data, origin=ORIGIN):
    output = BytesIO()
    host.serve(origin,BytesIO(data),output)
    buf = output.getvalue()
    assert len(buf)==4+host.HEADER.unpack(buf[:4])[0]
    assert b"secret" not in buf
    return json.loads(buf[4:])


def test_status_single_request_and_encryption(setup):
    j,api=setup
    assert run(frame(STATUS)*2)==OK
    api.status.assert_called_once()
    assert api.status.call_args.args[0] is j.return_value
    assert api.status.call_args.args[1].utcoffset().total_seconds()==0
    assert j.call_args.kwargs["initialize"] is False
    assert conninfo_to_dict(j.call_args.kwargs["dsn"])["sslmode"]=="require"


@pytest.mark.parametrize("origin",["", "chrome-extension://"+"b"*32+"/", ORIGIN+"?", ORIGIN.upper()])
def test_wrong_origin_denied_before_read(setup,origin):
    stream=Mock()
    assert host.handle(origin,stream)==host.INVALID
    stream.read.assert_not_called()
    setup[0].assert_not_called()


def test_role_privileges_rechecked_before_request(setup):
    host._check_login.side_effect=ValueError(URL)
    assert run(frame(STATUS))==host.UNAVAILABLE
    setup[0].assert_not_called()


def test_no_wildcards_or_multiple_origins(setup):
    host.MANIFEST.write_text(json.dumps(dict(name=host.NAME,type="stdio",allowed_origins=[ORIGIN,"*"])))
    assert run(frame(STATUS))==host.INVALID


@pytest.mark.parametrize("data",[b"",b"123",host.HEADER.pack(host.MAX_BYTES+1),host.HEADER.pack(2)+b"{",
                                  host.HEADER.pack(1)+b"\xff",frame(dict(action="status",dsn=URL)),
                                  frame(dict(action="submit",symbol="AMEX:SPY",session="2026-12-15",frames=[])),
                                  frame(dict(action="run"))])
def test_bad_frames(setup,data):
    assert run(data)==host.INVALID
    setup[0].assert_not_called()


@pytest.mark.parametrize("symbol",host.SYMBOLS)
def test_submit_filters_images_and_unknown_fields(setup,symbol):
    _,api=setup
    payload=dict(action="submit",session="2026-12-15",symbol=symbol,
                 frames=[dict(image="secret"+"x"*300376)]*7)
    def submit(*_):
        print(URL)
        print(URL,file=sys.stderr)
        return dict(OK, extra=URL, frames=payload["frames"])
    api.submit.side_effect=submit
    assert run(frame(payload))==OK
    assert api.submit.call_args.args[2]==payload


def test_only_fixed_errors_and_no_config_leaks(setup,monkeypatch):
    j,api=setup
    api.status.side_effect=RuntimeError(URL)
    assert run(frame(STATUS))==host.UNAVAILABLE
    api.status.side_effect=None
    api.status.return_value=dict(ok=False,reason=URL)
    assert run(frame(STATUS))==host.REJECTED
    api.status.return_value=dict(OK,received=[URL])
    assert run(frame(STATUS))==host.UNAVAILABLE
    monkeypatch.setenv(host.KEY,URL+"?sslmode=prefer")
    j.reset_mock()
    assert run(frame(STATUS))==host.UNAVAILABLE
    j.assert_not_called()


def test_private_setting_and_verified_tls(setup,monkeypatch,capsys):
    monkeypatch.delenv(host.KEY)
    host._private_path().parent.mkdir(parents=True)
    monkeypatch.setenv("MONITOR_JOURNAL_DSN",URL)
    (host.ROOT/".env").write_text(host.KEY+"="+URL+"\nMONITOR_JOURNAL_DSN="+URL)
    assert host._configured() is None
    value=URL+"?sslmode=verify-full"
    monkeypatch.setattr("builtins.input",lambda prompt:"2")
    check=Mock()
    monkeypatch.setattr(host,"_check_login",check)
    monkeypatch.setattr(host.getpass,"getpass",lambda prompt:value)
    monkeypatch.setattr(host.sys,"stdin",SimpleNamespace(isatty=lambda:True))
    assert host.configure()==0
    check.assert_called_once_with(host._secure_dsn(value))
    assert host._configured()==value
    assert conninfo_to_dict(host._secure_dsn(value))["sslmode"]=="verify-full"
    monkeypatch.setenv(host.KEY,URL)
    assert host._configured()==value
    assert "secret" not in str(capsys.readouterr())


@pytest.mark.parametrize("choice",["1","2",""])
def test_masked_installer_choices(setup,monkeypatch,capsys,choice):
    monkeypatch.delenv(host.KEY)
    host._private_path().parent.mkdir(parents=True)
    monkeypatch.setattr(host.sys,"stdin",SimpleNamespace(isatty=lambda:True))
    monkeypatch.setattr("builtins.input",lambda prompt:choice)
    owner="postgresql://admin:privateowner@db.invalid/test"
    prompt=Mock(return_value=owner)
    provision=Mock(return_value=URL)
    check=Mock(side_effect=None if choice=="1" else ValueError(owner))
    monkeypatch.setattr(host.getpass,"getpass",prompt)
    monkeypatch.setattr(host,"_provision",provision)
    monkeypatch.setattr(host,"_check_login",check)
    if choice=="1":
        assert host.configure()==0
        provision.assert_called_once_with(host._secure_dsn(owner))
        check.assert_called_once_with(host._secure_dsn(URL))
        assert host._configured()==URL
        assert "privateowner" not in host._private_path().read_text()
    else:
        assert host.configure()==1
        assert not host._private_path().exists()
        provision.assert_not_called()
        if not choice:
            prompt.assert_not_called()
    output=str(capsys.readouterr())
    assert "secret" not in output and "privateowner" not in output


def test_disposable_pg_restricted_login_and_updatable_view():
    """Only opt in with an empty, dedicated local database. No production credentials."""
    import psycopg
    from psycopg import sql
    dsn=os.getenv("QD_DISPOSABLE_MORNING_PG_DSN","")
    if not dsn:
        pytest.skip("Local disposable cluster with CREATEROLE required")
    params=conninfo_to_dict(dsn)
    assert params.get("host")=="127.0.0.1" and "service" not in params and "hostaddr" not in params
    with psycopg.connect(dsn,autocommit=True) as admin:
        assert admin.execute("SELECT to_regclass('public.qd25_observation')").fetchone()==(None,)
        admin.execute(research_journal.SCHEMA[0])
        user=None
        try:
            login=host._provision(dsn)
            user=conninfo_to_dict(login)["user"]
            assert user.startswith("qd_chart_")
            host._check_login(login)
            with pytest.raises(ValueError):
                host._check_login(dsn)
            at=datetime(2026,12,15,13,50,tzinfo=timezone.utc)
            admin.execute("INSERT INTO public.qd25_observation VALUES ('other','SPY','other','x','x','x')")
            journal=research_journal.Journal(dsn=login,initialize=False)
            args=("abc_chart_capture:2026-12-15:SPY","SPY","abc_chart_capture","2026-12-15",at,{})
            assert journal.insert(*args)
            assert not journal.insert(*args)
            with journal.connection() as db:
                assert db.execute("SELECT id FROM qd25_observation").fetchall()==[(args[0],)]
            for query in ("SELECT * FROM public.qd25_observation","DELETE FROM qd25_observation",
                          "UPDATE qd25_observation SET payload='changed'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege),journal.connection() as db:
                    db.execute(query)
            for ident,kind in (("other2","other"), ("wrong-id","abc_chart_capture")):
                with pytest.raises(psycopg.errors.WithCheckOptionViolation):
                    journal.insert(ident,"SPY",kind,"2026-12-15",at,{})
            admin.execute(sql.SQL("GRANT SELECT ON public.qd25_observation TO {}").format(sql.Identifier(user)))
            with pytest.raises(ValueError):
                host._check_login(login)
        finally:
            if user:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(user)))
            admin.execute("DROP TABLE public.qd25_observation")
            if user:
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(user)))
