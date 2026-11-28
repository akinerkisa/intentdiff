"""Record two actual browser sessions against disposable local SQLite databases."""
import argparse
from pathlib import Path
import os
from secrets import token_urlsafe
from socket import socket
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

from playwright.sync_api import expect, sync_playwright
import uvicorn

from intentdiff.api import create_app
from intentdiff.compiler import FakeProvider


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "recordings"


def hold(page, target, milliseconds=2000):
    page.locator(target).scroll_into_view_if_needed()
    page.wait_for_timeout(milliseconds)


def connect(page, secret):
    page.get_by_label("Operator secret").fill(secret)
    page.get_by_role("button", name="Connect").click()
    expect(page.locator("#notice")).to_have_text("Connected.")


def propose(page, text):
    page.get_by_label("Maintenance request").fill(text)
    page.get_by_role("button", name="Preview plan").click()
    expect(page.locator("#plan-status")).to_contain_text("READY_FOR_APPROVAL")
    expect(page.locator("#notice")).to_be_empty()


def approve(page):
    page.get_by_role("button", name="Approve exact revision").click()
    expect(page.locator("#plan-status")).to_contain_text("APPROVED")
    expect(page.locator("#notice")).to_be_empty()


def run(page, status):
    page.get_by_role("button", name="Execute approved plan").click()
    expect(page.locator("#run-status")).to_contain_text(status)
    expect(page.locator("#notice")).to_be_empty()
    hold(page, "#execution", 3500)


def verified(page, secret):
    dates = '"created_at":"2025-01-01T00:00:00Z","last_activity_at":"2025-01-01T00:00:00Z","updated_at":"2025-01-01T00:00:00Z"'
    fresh = '{"issues":[{"id":"fresh-voice","title":"How do I enable dictation?",' + dates + '},'
    fresh += '{"id":"fresh-export","title":"Export crashes when the header is empty",' + dates + '}]}'
    page.get_by_label("Import JSON").set_input_files(
        {"name": "fresh-synthetic.json", "mimeType": "application/json", "buffer": fresh.encode()}
    )
    expect(page.locator("#notice")).to_have_text("Imported 2 issues.")
    hold(page, "#issues")
    propose(page, "Triage at most 2 issues")
    hold(page, "#review", 3000)
    approve(page)
    hold(page, "#plan-status")
    run(page, "VERIFIED")
    expect(page.locator("#issues")).to_contain_text("question")
    expect(page.locator("#issues")).to_contain_text("bug")
    hold(page, "#issues")
    page.reload()
    connect(page, secret)
    expect(page.locator("#run-status")).to_contain_text("VERIFIED")
    expect(page.locator("#issues")).to_contain_text("question")
    hold(page, "#execution", 3000)


def incorrect_and_recovery(page, _secret):
    page.get_by_role("button", name="Load synthetic issues").click()
    expect(page.locator("#notice")).to_have_text("Imported 5 issues.")
    hold(page, "#issues")
    page.get_by_role("button", name="Propose four closes against a cap of three").click()
    expect(page.locator("#plan-status")).to_contain_text("REJECTED")
    expect(page.locator("#predicted")).to_contain_text("INV-04")
    expect(page.get_by_role("button", name="Approve exact revision")).to_be_disabled()
    hold(page, "#review", 4000)

    propose(page, "Close at most 2 issues inactive for 30 days with zero comments")
    approve(page)
    page.get_by_label("Issue ID").fill("seed-1")
    page.get_by_role("button", name="Add operator comment").click()
    expect(page.locator("#notice")).to_have_text("Operator comment added.")
    page.get_by_role("button", name="Execute approved plan").click()
    expect(page.locator("#plan-status")).to_contain_text("STALE")
    expect(page.locator("#notice")).to_contain_text("snapshot_changed")
    hold(page, "#review", 3000)

    propose(page, "Close at most 2 issues inactive for 30 days with zero comments")
    approve(page)
    page.get_by_label("Next write fault").select_option("fail_second")
    page.get_by_role("button", name="Arm fault").click()
    expect(page.locator("#notice")).to_contain_text("fail_second")
    hold(page, "#demo")
    run(page, "COMPENSATED")
    expect(page.locator("#observed")).to_contain_text('"observed_diff": []')
    expect(page.locator("#events")).to_contain_text("reverse_verified_owned_changes")
    expect(page.locator("#issues tr").filter(has_text="seed-2")).to_contain_text("open")
    expect(page.locator("#issues tr").filter(has_text="seed-2")).to_contain_text("3")


def record(browser, directory, name, scenario):
    secret = token_urlsafe(30)
    application = create_app(directory / (name + ".sqlite"), secret, provider=FakeProvider(), demo_faults=True)
    with socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(application, log_level="error", proxy_headers=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started:
                if monotonic() >= deadline or not thread.is_alive():
                    raise RuntimeError("Local demo server did not start")
                sleep(0.05)
            context = browser.new_context(
                viewport={"width": 1440, "height": 960}, record_video_dir=directory,
                record_video_size={"width": 1440, "height": 960},
            )
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(f"http://127.0.0.1:{port}/")
            expect(page.get_by_role("heading", name="IntentDiff")).to_be_visible()
            connect(page, secret)
            scenario(page, secret)
            assert not errors, errors
            video = page.video
            context.close()
            video.save_as(OUTPUT / (name + ".webm"))
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-benchmark", action="store_true")
    args = parser.parse_args()

    def workflow(page, secret):
        verified(page, secret)
        if args.check_benchmark:
            page.get_by_role("button", name="Load measured results").click()
            expect(page.locator("#bench-rows")).to_contain_text("Full runtime")
            expect(page.locator("#bench-rows tr").filter(has_text="Full runtime")).to_contain_text("0 / 11")
            hold(page, "#benchmark-summary", 3000)

    OUTPUT.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="intentdiff-demo-") as tmp, sync_playwright() as playwright:
        channel = os.getenv("INTENTDIFF_BROWSER_CHANNEL") or ("chrome" if os.name == "nt" else None)
        browser = playwright.chromium.launch(channel=channel)
        record(browser, Path(tmp), "verified-workflow", workflow)
        record(browser, Path(tmp), "incorrect-decision-and-recovery", incorrect_and_recovery)
        browser.close()
    print("Two browser recordings saved; all UI assertions passed.")


if __name__ == "__main__":
    main()
