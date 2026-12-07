import json

import httpx

from scripts.validate_ats_slugs import (
    _url_for,
    extract_slugs,
    load_config,
    validate_and_save_config,
    validate_config_slugs,
)


def test_load_config_prefers_active_then_example(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    active = config_dir / "ats_companies.json"
    example = config_dir / "ats_companies.example.json"
    active.write_text(json.dumps({"greenhouse": ["active"]}), encoding="utf-8")
    example.write_text(json.dumps({"greenhouse": ["example"]}), encoding="utf-8")

    assert load_config(tmp_path)["greenhouse"] == ["active"]
    active.unlink()
    assert load_config(tmp_path)["greenhouse"] == ["example"]


def test_extract_slugs_supports_string_lists_and_collector_objects():
    config = {
        "gupy": ["gupyco", {"subdomain": "another-gupy"}],
        "greenhouse": ["greenhouseco", {"board_token": "another-gh"}],
        "lever": ["leverco", {"site": "another-lever"}],
        "ashby": ["ashbyco", {"board": "another-ashby"}],
        "workable": ["workableco", {"account": "another-workable"}],
        "smartrecruiters": [
            "smartrecruitersco",
            {"company_slug": "another-smartrecruiters"},
        ],
    }

    assert extract_slugs(config) == {
        "gupy": ["gupyco", "another-gupy"],
        "greenhouse": ["greenhouseco", "another-gh"],
        "lever": ["leverco", "another-lever"],
        "ashby": ["ashbyco", "another-ashby"],
        "workable": ["workableco", "another-workable"],
        "smartrecruiters": ["smartrecruitersco", "another-smartrecruiters"],
    }


def test_gupy_validation_uses_public_career_page():
    assert _url_for("gupy", "gupyco") == "https://gupyco.gupy.io/"


def test_new_platform_validation_urls():
    assert _url_for("workable", "workableco") == (
        "https://apply.workable.com/api/v1/widget/accounts/workableco"
    )
    assert _url_for("smartrecruiters", "smartrecruitersco") == (
        "https://api.smartrecruiters.com/v1/companies/"
        "smartrecruitersco/postings?limit=1"
    )


def test_new_platform_validation_checks_public_json_shapes():
    config = {
        "workable": ["valid-workable", "bad-workable"],
        "smartrecruiters": ["valid-smartrecruiters", "bad-smartrecruiters"],
    }

    def fake_get(url, *, headers, timeout):
        if "valid-workable" in url:
            return httpx.Response(200, json={"name": "Company", "jobs": []})
        if "bad-workable" in url:
            return httpx.Response(200, json={"error": "not an account"})
        if "valid-smartrecruiters" in url:
            return httpx.Response(200, json={"totalFound": 0, "content": []})
        return httpx.Response(200, json={"error": "not a board"})

    reports = validate_config_slugs(
        config,
        platforms=("workable", "smartrecruiters"),
        http_get=fake_get,
        sleep_fn=lambda _delay: None,
        progress=lambda _message: None,
    )

    assert reports["workable"].valid == ["valid-workable"]
    assert reports["workable"].invalid == [("bad-workable", 200)]
    assert reports["smartrecruiters"].valid == ["valid-smartrecruiters"]
    assert reports["smartrecruiters"].invalid == [("bad-smartrecruiters", 200)]


def test_validation_reports_valid_invalid_and_network_errors():
    seen = []
    waits = []

    def fake_get(url, *, headers, timeout):
        seen.append((url, headers, timeout))
        if "network-error" in url:
            raise httpx.ConnectError("connection refused")
        return httpx.Response(200 if "valid" in url else 404)

    reports = validate_config_slugs(
        {"greenhouse": ["valid-board", "old-board", "network-error-board"]},
        http_get=fake_get,
        sleep_fn=waits.append,
        progress=lambda _message: None,
    )

    assert reports["greenhouse"].valid == ["valid-board"]
    assert reports["greenhouse"].invalid == [("old-board", 404)]
    assert reports["greenhouse"].network_errors == ["network-error-board"]
    assert len(seen) == 3
    assert all(request[1]["User-Agent"].startswith("Mozilla/") for request in seen)
    assert all(request[2] == 6 for request in seen)
    assert waits == [0.5, 0.5]


def test_validate_and_save_keeps_only_slugs_with_http_200(tmp_path):
    config_path = tmp_path / "ats_companies.json"
    config = {
        "gupy": ["valid-gupy", "old-gupy"],
        "greenhouse": [{"board_token": "valid-gh", "company": "Example"}],
        "lever": ["network-error-lever"],
        "ashby": [],
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")

    def fake_get(url, *, headers, timeout):
        if "old-gupy" in url:
            return httpx.Response(404)
        if "network-error" in url:
            raise httpx.ConnectError("connection refused")
        return httpx.Response(200)

    saved = validate_and_save_config(
        config_path,
        http_get=fake_get,
        sleep_fn=lambda _delay: None,
        progress=lambda _message: None,
    )

    assert saved["gupy"] == ["valid-gupy"]
    assert saved["greenhouse"] == [{"board_token": "valid-gh", "company": "Example"}]
    assert saved["lever"] == []
    assert json.loads(config_path.read_text(encoding="utf-8")) == saved


def test_platform_only_validation_preserves_other_platforms(tmp_path):
    config_path = tmp_path / "ats_companies.json"
    config = {
        "gupy": ["valid-gupy", "old-gupy"],
        "greenhouse": ["keep-greenhouse"],
        "lever": ["keep-lever"],
        "ashby": ["keep-ashby"],
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")

    def fake_get(url, *, headers, timeout):
        return httpx.Response(200 if "valid-gupy" in url else 404)

    saved = validate_and_save_config(
        config_path,
        platforms=("gupy",),
        http_get=fake_get,
        sleep_fn=lambda _delay: None,
        progress=lambda _message: None,
    )

    assert saved == {
        "gupy": ["valid-gupy"],
        "greenhouse": ["keep-greenhouse"],
        "lever": ["keep-lever"],
        "ashby": ["keep-ashby"],
    }