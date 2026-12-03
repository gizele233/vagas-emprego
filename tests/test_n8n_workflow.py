import json
from pathlib import Path


def test_approved_job_sends_caption_and_pdf_in_one_telegram_operation():
    workflow = json.loads(
        Path("n8n/normalized-job-relay.example.json").read_text(encoding="utf-8")
    )
    nodes = {node["name"]: node for node in workflow["nodes"]}

    assert "Send job details to Telegram" not in nodes
    document = nodes["Send adapted resume to Telegram"]
    assert document["parameters"]["operation"] == "sendDocument"
    assert document["parameters"]["binaryData"] is True
    assert (
        document["parameters"]["additionalFields"]["caption"]
        == "={{ $('Process job in Python').first().json.telegram_message }}"
    )
    assert document["parameters"]["additionalFields"]["parse_mode"] == "HTML"

    connections = workflow["connections"]
    assert (
        connections["Passed score threshold?"]["main"][0][0]["node"]
        == "Prepare adapted resume PDF"
    )
    assert (
        connections["Prepare adapted resume PDF"]["main"][0][0]["node"]
        == "Send adapted resume to Telegram"
    )
    assert (
        connections["Send adapted resume to Telegram"]["main"][0][0]["node"]
        == "Confirm Telegram delivery"
    )
