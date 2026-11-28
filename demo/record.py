"""Record two actual browser sessions against disposable local SQLite databases."""
import argparse
import os
from pathlib import Path
from secrets import token_urlsafe
from socket import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

from playwright.sync_api import expect, sync_playwright
import uvicorn

from intentdiff.api import create_app
from intentdiff.compiler import FakeProvider


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "recordings"


def hold(page, target, milliseconds=2000, *, shot=None, caption=None):
    page.locator(target).scroll_into_view_if_needed()
    page.wait_for_timeout(milliseconds)


def submission_presenter(gallery):
    def show(page, target, milliseconds=2000, *, shot=None, caption=None):
        page.evaluate("document.querySelector('#demo-caption')?.remove()")
        page.locator(target).scroll_into_view_if_needed()
        if shot:
            page.screenshot(path=gallery / (shot + ".png"), animations="disabled")
        if caption:
            visible = page.evaluate("""(text) => {
                const caption = document.createElement("aside");
                caption.id = "demo-caption";
                caption.textContent = text;
                Object.assign(caption.style, {
                    position: "fixed", bottom: "18px", left: "50%",
                    transform: "translateX(-50%)", zIndex: "10000",
                    width: "min(1000px, 90vw)", padding: "12px 20px",
                    color: "white", background: "#162329", borderRadius: "8px",
                    font: "600 21px/1.4 system-ui, sans-serif",
                    textAlign: "center", pointerEvents: "none",
                });
                document.body.append(caption);
                return getComputedStyle(caption).position === "fixed";
            }""", caption)
            assert visible, "Recording caption is not visible"
        page.wait_for_timeout(round(milliseconds * 3.6))
    return show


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


def run(page, status, show=hold, *, shot=None, caption=None):
    page.get_by_role("button", name="Execute approved plan").click()
    expect(page.locator("#run-status")).to_contain_text(status)
    expect(page.locator("#notice")).to_be_empty()
    show(page, "#execution", 3500, shot=shot, caption=caption)


def verified(page, secret, show=hold):
    dates = '"created_at":"2025-01-01T00:00:00Z","last_activity_at":"2025-01-01T00:00:00Z","updated_at":"2025-01-01T00:00:00Z"'
    fresh = '{"issues":[{"id":"fresh-voice","title":"How do I enable dictation?",' + dates + '},'
    fresh += '{"id":"fresh-export","title":"Export crashes when the header is empty",' + dates + '}]}'
    page.get_by_label("Import JSON").set_input_files(
        {"name": "fresh-synthetic.json", "mimeType": "application/json", "buffer": fresh.encode()}
    )
    expect(page.locator("#notice")).to_have_text("Imported 2 issues.")
    show(page, "header", 3500, shot="01-workspace",
         caption="IntentDiff previews, approves and verifies issue changes. This demo uses synthetic issues and SQLite.")
    propose(page, "Triage at most 2 issues")
    show(page, "#review", 3900, shot="02-plan-review",
         caption="The plan proposes two labels and shows the issue text supporting each classification.")
    approve(page)
    show(page, "#plan-status", 2500,
         caption="Approval is bound to this exact plan revision and the reviewed issue snapshot.")
    run(page, "VERIFIED", show, shot="03-verified-effects",
        caption="The verifier reads SQLite independently and confirms the approved labels were written.")
    expect(page.locator("#issues")).to_contain_text("question")
    expect(page.locator("#issues")).to_contain_text("bug")
    show(page, "#issues", 2400, caption="Both issue labels and record versions changed in the tracker.")
    page.reload()
    connect(page, secret)
    expect(page.locator("#run-status")).to_contain_text("VERIFIED")
    expect(page.locator("#issues")).to_contain_text("question")
    show(page, "#execution", 2800, caption="The labels and run evidence are still present after a refresh.")


def incorrect_and_recovery(page, _secret, show=hold, *, show_conflict=False):
    page.get_by_role("button", name="Load synthetic issues").click()
    expect(page.locator("#notice")).to_have_text("Imported 5 issues.")
    show(page, "#issues", 2000, caption="Next, use a separate dataset to exercise failures in the real runtime.")
    page.get_by_role("button", name="Propose four closes against a cap of three").click()
    expect(page.locator("#plan-status")).to_contain_text("REJECTED")
    expect(page.locator("#predicted")).to_contain_text("INV-04")
    expect(page.get_by_role("button", name="Approve exact revision")).to_be_disabled()
    show(page, "#review", 4300, shot="04-budget-rejection",
         caption="Four closes exceed the request's limit of three. INV-04 rejects the whole plan before any write.")

    propose(page, "Close at most 2 issues inactive for 30 days with zero comments")
    approve(page)
    page.get_by_label("Issue ID").fill("seed-1")
    page.get_by_role("button", name="Add operator comment").click()
    expect(page.locator("#notice")).to_have_text("Operator comment added.")
    page.get_by_role("button", name="Execute approved plan").click()
    expect(page.locator("#plan-status")).to_contain_text("STALE")
    expect(page.locator("#notice")).to_contain_text("snapshot_changed")
    show(page, "#review", 3400, shot="05-stale-approval",
         caption="A comment changes the reviewed issue snapshot. The approval is stale and the run cannot start.")

    propose(page, "Close at most 2 issues inactive for 30 days with zero comments")
    approve(page)
    page.get_by_label("Next write fault").select_option("fail_second")
    page.get_by_role("button", name="Arm fault").click()
    expect(page.locator("#notice")).to_contain_text("fail_second")
    show(page, "#demo", 2300, caption="This controlled fault makes the second database action fail.")
    run(page, "COMPENSATED", show, shot="06-compensation",
        caption="The runtime reverses its verified first write. The task remains failed and the recovery is recorded.")
    expect(page.locator("#observed")).to_contain_text('"observed_diff": []')
    expect(page.locator("#events")).to_contain_text("reverse_verified_owned_changes")
    expect(page.locator("#issues tr").filter(has_text="seed-2")).to_contain_text("open")
    expect(page.locator("#issues tr").filter(has_text="seed-2")).to_contain_text("3")
    if show_conflict:
        propose(page, "Close at most 2 issues inactive for 30 days with zero comments")
        approve(page)
        page.get_by_label("Next write fault").select_option("conflict_second")
        page.get_by_role("button", name="Arm fault").click()
        expect(page.locator("#notice")).to_contain_text("conflict_second")
        run(page, "MANUAL_REVIEW", show, shot="07-recovery-conflict",
            caption="This time an operator edit conflicts with recovery. IntentDiff preserves the edit and asks for manual review.")
        expect(page.locator("#run-summary")).to_contain_text("Operator edit preserved")


def record(browser, directory, name, scenario, destination):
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
            video.save_as(destination)
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-benchmark", action="store_true")
    parser.add_argument("--submission", type=Path, metavar="DIRECTORY",
                        help="Create a captioned MP4 and PNG gallery in a new directory")
    args = parser.parse_args()

    show = hold
    if args.submission:
        args.submission.mkdir(parents=True, exist_ok=False)
        gallery = args.submission / "gallery"
        gallery.mkdir()
        show = submission_presenter(gallery)
    else:
        OUTPUT.mkdir(exist_ok=True)

    def workflow(page, secret):
        verified(page, secret, show)
        if args.check_benchmark or args.submission:
            page.get_by_role("button", name="Load measured results").click()
            expect(page.locator("#bench-rows")).to_contain_text("Full runtime")
            expect(page.locator("#bench-rows tr").filter(has_text="Full runtime")).to_contain_text("0 / 11")
            show(page, "#benchmark-summary", 3500, shot="08-crashlab-results",
                 caption="In 11 controlled cases, the full runtime produced zero forbidden effects and passed all eight failure cases.")

    def recovery(page, secret):
        incorrect_and_recovery(page, secret, show, show_conflict=bool(args.submission))

    with TemporaryDirectory(prefix="intentdiff-demo-") as tmp, sync_playwright() as playwright:
        channel = os.getenv("INTENTDIFF_BROWSER_CHANNEL") or ("chrome" if os.name == "nt" else None)
        browser = playwright.chromium.launch(channel=channel)
        directory = Path(tmp)
        video_directory = directory if args.submission else OUTPUT
        normal = video_directory / "verified-workflow.webm"
        failures = video_directory / "incorrect-decision-and-recovery.webm"
        record(browser, directory, "verified-workflow", workflow, normal)
        record(browser, directory, "incorrect-decision-and-recovery", recovery, failures)
        browser.close()
        if args.submission:
            subprocess.run([
                "ffmpeg", "-n", "-loglevel", "error", "-i", str(normal), "-i", str(failures),
                "-filter_complex", "[0:v]setpts=PTS-STARTPTS[v0];[1:v]setpts=PTS-STARTPTS[v1];"
                "[v0][v1]concat=n=2:v=1:a=0[v]",
                "-map", "[v]", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(args.submission / "intentdiff-devpost.mp4"),
            ], check=True)
    print("Two browser recordings saved; all UI assertions passed.")


if __name__ == "__main__":
    main()
