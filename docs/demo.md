# Demo

Playback is silent and uses the visibly labeled deterministic test/demo provider. The session opens the real local workspace backed by a disposable SQLite database. Browser assertions check the UI after each important transition.

- [Upload-ready MP4](../demo/intentdiff-demo.mp4) combines the two browser sessions. [Gallery frames](../demo/gallery) are actual captures from those recordings.
- [Verified workflow](../demo/recordings/verified-workflow.webm) imports previously unseen synthetic records, proposes triage, approves, executes, verifies labels and reloads to show persistence.
- [Incorrect decision and recovery](../demo/recordings/incorrect-decision-and-recovery.webm) shows four proposed closes rejected by INV-04, approval invalidated by a subsequent operator comment, then compensation after an injected second-action failure.

To record again, install Playwright 1.59.0 and run `python -m playwright install chromium` to install the video tools and Chromium. Run `python -m demo.record`. On Windows the recorder defaults to installed Chrome. Set `INTENTDIFF_BROWSER_CHANNEL` to `msedge` for Edge. The two recordings are separate technical clips and do not include a spoken submission pitch.

## Example import

```json
{
  "issues": [
    {
      "id": "fresh-layout",
      "title": "Table export crashes when width is zero",
      "created_at": "2025-01-01T00:00:00Z",
      "last_activity_at": "2025-01-01T00:00:00Z",
      "updated_at": "2025-01-01T00:00:00Z"
    }
  ]
}
```
