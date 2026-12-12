from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app import create_app, db
from app.providers import send_whatsapp_message
from app.scheduler_service import process_due_reminders
from app.scheduling import build_wa_me_url, compute_next_run_utc, normalize_phone, render_message


@pytest.fixture()
def client(tmp_path):
    db_file = str(tmp_path / "test_reminders.db")
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_file,
            "START_SCHEDULER": False,
            "APP_PASSWORD": "",
        }
    )
    with app.test_client() as test_client:
        yield test_client, db_file


def test_normalize_au_phones():
    assert normalize_phone("0412 345 678") == "+61412345678"
    assert normalize_phone("412345678") == "+61412345678"
    assert normalize_phone("61412345678") == "+61412345678"
    assert normalize_phone("+61 412-345-678") == "+61412345678"
    assert normalize_phone("+1 (415) 555-2671") == "+14155552671"
    with pytest.raises(ValueError):
        normalize_phone("123")


def test_compute_next_run_schedules():
    # Wednesday 2026-02-04 00:00 UTC == 2026-02-04 11:00 AEDT (Australia/Sydney is UTC+11 in Feb)
    ref = datetime(2026, 2, 4, 0, 0, tzinfo=timezone.utc)

    # Weekly on Friday (dow=4) at 09:00 AEDT -> 2026-02-06 09:00 AEDT == 2026-02-05 22:00 UTC
    weekly_iso = compute_next_run_utc(
        frequency="weekly",
        send_time="09:00",
        day_of_week=4,
        timezone_name="Australia/Sydney",
        after_utc=ref,
    )
    assert weekly_iso == "2026-02-05T22:00:00+00:00"

    # Monthly on day 31 in Feb 2026 -> clamps to Feb 28 09:00 AEDT == 2026-02-27 22:00 UTC
    monthly_iso = compute_next_run_utc(
        frequency="monthly",
        send_time="09:00",
        day_of_month=31,
        timezone_name="Australia/Sydney",
        after_utc=ref,
    )
    assert monthly_iso == "2026-02-27T22:00:00+00:00"

    # Every 3 days from 2026-02-01 at 12:00 AEDT -> 2026-02-04 12:00 AEDT is in the future from 11:00 AEDT!
    n_days_iso = compute_next_run_utc(
        frequency="every_n_days",
        send_time="12:00",
        interval_days=3,
        anchor_date="2026-02-01",
        timezone_name="Australia/Sydney",
        after_utc=ref,
    )
    assert n_days_iso == "2026-02-04T01:00:00+00:00"


def test_render_message_and_wa_me():
    customer = {
        "name": "Liam Taylor",
        "phone": "+61412345678",
        "car_model": "Toyota Camry",
        "rego": "ABC123",
        "rent_amount": 280,
        "currency": "AUD",
        "timezone": "Australia/Sydney",
        "next_run_at": "2026-02-05T22:00:00+00:00",
        "custom_message": "",
    }
    settings = {
        "business_name": "Sydney Rentals",
        "pay_details": "PayID: 0400111222",
        "default_template": "Hi {first_name}, {amount} for {car} via {pay_details}",
        "timezone": "Australia/Sydney",
    }
    msg = render_message(customer, settings)
    assert msg == "Hi Liam, $280 for Toyota Camry (ABC123) via PayID: 0400111222"
    url = build_wa_me_url(customer["phone"], msg)
    assert url.startswith("https://wa.me/61412345678?text=")


def test_customer_crud_mark_paid_and_send_now(client):
    test_client, db_file = client

    # Create
    resp = test_client.post(
        "/api/customers",
        json={
            "name": "Sarah Connor",
            "phone": "0411 222 333",
            "car_model": "Mazda 3",
            "rego": "xyz789",
            "rent_amount": 250,
            "frequency": "weekly",
            "day_of_week": 4,
            "send_time": "09:30",
        },
    )
    assert resp.status_code == 201
    cust = resp.get_json()["customer"]
    assert cust["phone"] == "+61411222333"
    assert cust["rego"] == "XYZ789"
    assert cust["status"] == "active"
    cid = cust["id"]

    # Send Now (dry_run)
    send_resp = test_client.post(f"/api/customers/{cid}/send-now", json={})
    assert send_resp.status_code == 200
    assert send_resp.get_json()["status"] == "simulated"

    # Mark Paid advances schedule
    prev_next = cust["next_run_at"]
    paid_resp = test_client.post(f"/api/customers/{cid}/mark-paid")
    assert paid_resp.status_code == 200
    updated_cust = paid_resp.get_json()["customer"]
    assert updated_cust["last_paid_at"] is not None
    assert updated_cust["next_run_at"] != prev_next

    # Pause & Resume
    tog_resp = test_client.post(f"/api/customers/{cid}/toggle")
    assert tog_resp.status_code == 200
    assert tog_resp.get_json()["customer"]["status"] == "paused"

    # Logs exist
    logs_resp = test_client.get("/api/logs")
    assert logs_resp.status_code == 200
    assert len(logs_resp.get_json()["logs"]) >= 2

    # Delete
    del_resp = test_client.delete(f"/api/customers/{cid}")
    assert del_resp.status_code == 200


def test_scheduler_processes_due_and_completes_once(client):
    _, db_file = client
    past_iso = "2020-01-01T00:00:00+00:00"

    weekly = db.create_customer(
        {
            "name": "Weekly Driver",
            "phone": "+61400000001",
            "rent_amount": 300,
            "frequency": "weekly",
            "send_time": "09:00",
            "day_of_week": 0,
            "next_run_at": past_iso,
        },
        db_path=db_file,
    )
    once = db.create_customer(
        {
            "name": "One Time Driver",
            "phone": "+61400000002",
            "rent_amount": 150,
            "frequency": "once",
            "send_time": "09:00",
            "anchor_date": "2020-01-01",
            "next_run_at": past_iso,
        },
        db_path=db_file,
    )

    results = process_due_reminders(db_path=db_file)
    assert len(results) == 2

    w_after = db.get_customer(weekly["id"], db_path=db_file)
    assert w_after["status"] == "active"
    assert w_after["next_run_at"] > past_iso

    o_after = db.get_customer(once["id"], db_path=db_file)
    assert o_after["status"] == "completed"
    assert o_after["next_run_at"] is None


def test_meta_and_twilio_providers_mocked():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b'{"messages":[{"id":"wamid.123"}]}'
    mock_resp.json.return_value = {"messages": [{"id": "wamid.123"}]}

    with patch("app.providers.requests.post", return_value=mock_resp) as post_mock:
        res = send_whatsapp_message(
            "+61412345678",
            "Rent due",
            {
                "provider": "meta_cloud",
                "meta_phone_number_id": "999",
                "meta_access_token": "secret",
            },
        )
        assert res.success is True
        assert res.external_id == "wamid.123"
        assert post_mock.called

    mock_twilio = MagicMock()
    mock_twilio.status_code = 201
    mock_twilio.content = b'{"sid":"SM999"}'
    mock_twilio.json.return_value = {"sid": "SM999"}

    with patch("app.providers.requests.post", return_value=mock_twilio) as post_mock:
        res = send_whatsapp_message(
            "+61412345678",
            "Rent due",
            {
                "provider": "twilio",
                "twilio_account_sid": "AC123",
                "twilio_auth_token": "tok",
                "twilio_whatsapp_from": "whatsapp:+14155238886",
            },
        )
        assert res.success is True
        assert res.external_id == "SM999"
        assert post_mock.called


def test_password_protection(tmp_path):
    db_file = str(tmp_path / "auth.db")
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_file,
            "START_SCHEDULER": False,
            "APP_PASSWORD": "my-secret-pin",
        }
    )
    with app.test_client() as tc:
        assert tc.get("/api/dashboard").status_code == 401
        assert tc.get("/api/health").status_code == 200
        login_res = tc.post("/login", data={"password": "my-secret-pin"}, follow_redirects=False)
        assert login_res.status_code == 302
        assert tc.get("/api/dashboard").status_code == 200


def test_ntfy_scheduled_alert_and_mark_sent(tmp_path):
    db_file = str(tmp_path / "ntfy.db")
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_file,
            "START_SCHEDULER": False,
            "APP_PASSWORD": "",
        }
    )
    db.update_settings(
        {
            "provider": "ntfy",
            "ntfy_server": "https://ntfy.sh",
            "ntfy_topic": "test-aus-rent-secret",
            "ntfy_app_url": "https://rent.example.com",
        },
        db_path=db_file,
    )
    cust = db.create_customer(
        {
            "name": "Noah Smith",
            "phone": "+61412000111",
            "car_model": "Hyundai i30",
            "rego": "AUS111",
            "rent_amount": 260,
            "frequency": "weekly",
            "send_time": "09:00",
            "day_of_week": 4,
            "next_run_at": "2020-01-01T00:00:00+00:00",
        },
        db_path=db_file,
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-type": "application/json"}
    mock_resp.content = b'{"id":"ntfy123"}'
    mock_resp.json.return_value = {"id": "ntfy123"}

    with patch("app.providers.requests.post", return_value=mock_resp) as post_mock:
        results = process_due_reminders(db_path=db_file)
        assert len(results) == 1
        assert results[0]["status"] == "notified"
        assert post_mock.called
        call_kwargs = post_mock.call_args.kwargs
        assert "WhatsApp Chat" in call_kwargs["headers"]["Actions"]
        assert "https://wa.me/61412000111" in call_kwargs["headers"]["Actions"]

    after = db.get_customer(cust["id"], db_path=db_file)
    assert after["pending_manual_send"] == 1

    with app.test_client() as tc:
        res = tc.post(f"/api/customers/{cust['id']}/mark-sent")
        assert res.status_code == 200
        assert res.get_json()["customer"]["pending_manual_send"] is False


def test_cron_tick_secret_and_postgres_sql_helpers(tmp_path, monkeypatch):
    db_file = str(tmp_path / "cron.db")
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_file,
            "START_SCHEDULER": False,
            "APP_PASSWORD": "pin",
        }
    )
    monkeypatch.setenv("CRON_SECRET", "super-cron-token")

    with app.test_client() as tc:
        assert tc.get("/api/cron/tick").status_code == 401
        assert tc.get("/api/cron/tick?token=wrong").status_code == 401
        ok = tc.get("/api/cron/tick?token=super-cron-token")
        assert ok.status_code == 200
        assert ok.get_json()["ok"] is True

    assert db.is_postgres("postgresql://user:pass@db.example.com:5432/app") is True
    assert db.is_postgres(db_file) is False
    assert db._sql("postgres", "SELECT * FROM customers WHERE id = ?") == "SELECT * FROM customers WHERE id = %s"


def test_licence_group_target_and_login_back_fix(tmp_path):
    db_file = str(tmp_path / "feat.db")
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_file,
            "START_SCHEDULER": False,
            "APP_PASSWORD": "9988",
        }
    )
    with app.test_client() as tc:
        login_page = tc.get("/login")
        assert login_page.status_code == 200
        assert "no-store" in login_page.headers.get("Cache-Control", "")

        tc.post("/login", data={"password": "9988"}, follow_redirects=False)
        # Pressing Back to /login when already authenticated redirects straight to /
        back_res = tc.get("/login", follow_redirects=False)
        assert back_res.status_code == 302

        created = tc.post(
            "/api/customers",
            json={
                "name": "Jack Ryan",
                "phone": "",
                "driver_licence": "nsw 99887766",
                "licence_expiry": "2028-06-30",
                "car_model": "Kia Cerato",
                "rego": "kia123",
                "rent_amount": 275,
                "send_target": "group",
                "whatsapp_group_name": "Cerato KIA123",
                "whatsapp_group_link": "https://chat.whatsapp.com/AbCdEf123",
                "frequency": "weekly",
                "day_of_week": 4,
                "send_time": "09:00",
            },
        )
        assert created.status_code == 201
        cust = created.get_json()["customer"]
        assert cust["driver_licence"] == "NSW 99887766"
        assert cust["send_target"] == "group"
        assert cust["phone"] == ""
        assert cust["wa_me_url"] == ""
        assert cust["whatsapp_group_name"] == "Cerato KIA123"


def test_car_expenses_vs_rent_revenue_finance(client):
    test_client, _ = client
    c_res = test_client.post(
        "/api/customers",
        json={
            "name": "Olivia Pope",
            "phone": "0422 111 222",
            "car_model": "Toyota Corolla",
            "rego": "cor111",
            "rent_amount": 300,
            "frequency": "weekly",
        },
    )
    cid = c_res.get_json()["customer"]["id"]

    # Mark paid logs $300 rent revenue for COR111
    assert test_client.post(f"/api/customers/{cid}/mark-paid", json={}).status_code == 200
    # Add $120 servicing expense for COR111
    exp_res = test_client.post(
        "/api/expenses",
        json={
            "rego": "cor111",
            "car_model": "Toyota Corolla",
            "category": "Servicing",
            "amount": 120,
            "expense_date": "2026-12-12",
            "description": "Oil filter + wiper blades",
        },
    )
    assert exp_res.status_code == 201

    fin_res = test_client.get("/api/finance?period=all")
    assert fin_res.status_code == 200
    fin = fin_res.get_json()
    assert fin["summary"]["total_revenue"] == 300.0
    assert fin["summary"]["total_expenses"] == 120.0
    assert fin["summary"]["net_profit"] == 180.0
    assert fin["cars"][0]["rego"] == "COR111"
    assert fin["cars"][0]["net_profit"] == 180.0

    # Delete expense updates net profit cleanly
    exp_id = exp_res.get_json()["expense"]["id"]
    assert test_client.delete(f"/api/expenses/{exp_id}").status_code == 200
    assert test_client.get("/api/finance").get_json()["summary"]["net_profit"] == 300.0


def test_qa_edge_cases(tmp_path):
    db_file = str(tmp_path / "qa.db")
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_file,
            "START_SCHEDULER": False,
            "APP_PASSWORD": "pin1",
        }
    )
    with app.test_client() as tc:
        # Open redirect protection on /login?next=...
        r = tc.post("/login?next=https://evil.example.com", data={"password": "pin1"}, follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["Location"].endswith("/")

        # Group without group name/link should fail 400
        bad_grp = tc.post(
            "/api/customers",
            json={"name": "Missing Group", "send_target": "group", "rent_amount": 200},
        )
        assert bad_grp.status_code == 400

        # Group with spaces in rego + empty phone succeeds and mark-paid/mark-sent work
        grp = tc.post(
            "/api/customers",
            json={
                "name": "Group Driver",
                "phone": "",
                "car_model": "Camry",
                "rego": "ABC 123",
                "rent_amount": 250,
                "send_target": "group",
                "whatsapp_group_name": "Camry Group",
            },
        )
        assert grp.status_code == 201
        gid = grp.get_json()["customer"]["id"]
        assert tc.post(f"/api/customers/{gid}/mark-sent").status_code == 200
        assert tc.post(f"/api/customers/{gid}/mark-paid", json={"amount": ""}).status_code == 200

        # Expense with "ABC123" (no space) merges into same car bucket as "ABC 123"
        assert (
            tc.post(
                "/api/expenses",
                json={"rego": "ABC123", "category": "Rego", "amount": 50, "expense_date": "2026-12-12"},
            ).status_code
            == 201
        )
        fin = tc.get("/api/finance?period=all").get_json()
        assert len(fin["cars"]) == 1
        assert fin["cars"][0]["revenue"] == 250.0
        assert fin["cars"][0]["expenses"] == 50.0
        assert fin["cars"][0]["net_profit"] == 200.0

        # Preview with empty numeric strings & logs with invalid limit do not 500
        prev = tc.post(
            "/api/preview-message",
            json={"frequency": "monthly", "day_of_month": "", "interval_days": ""},
        )
        assert prev.status_code == 200
        assert tc.get("/api/logs?limit=bad").status_code == 200

    # Providers fail cleanly when phone is empty
    res_meta = send_whatsapp_message("", "hi", {"provider": "meta_cloud", "meta_phone_number_id": "1", "meta_access_token": "t"})
    assert res_meta.success is False
    res_twilio = send_whatsapp_message("", "hi", {"provider": "twilio", "twilio_account_sid": "s", "twilio_auth_token": "t", "twilio_whatsapp_from": "+1"})
    assert res_twilio.success is False
