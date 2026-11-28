# Demo

Playback is silent and uses the visibly labeled deterministic test/demo provider. The session opens the real local workspace backed by a disposable SQLite database. Browser assertions check the UI after each important transition.

- [Devpost MP4](../demo/submission/intentdiff-devpost.mp4) includes English captions, verified effects, stale approval, whole-plan rejection, compensation, a recovery conflict and measured CrashLab results. The [Devpost gallery](../demo/submission/gallery) contains 1440 × 960 captures from the same browser runs.
- [Short MP4](../demo/intentdiff-demo.mp4) combines the original two browser sessions. [Original gallery frames](../demo/gallery) are actual captures from those recordings.
- [Verified workflow](../demo/recordings/verified-workflow.webm) imports previously unseen synthetic records, proposes triage, approves, executes, verifies labels and reloads to show persistence.
- [Incorrect decision and recovery](../demo/recordings/incorrect-decision-and-recovery.webm) shows four proposed closes rejected by INV-04, approval invalidated by a subsequent operator comment, then compensation after an injected second-action failure.

To record again, install Playwright 1.59.0 and run `python -m playwright install chromium` to install the video tools and Chromium. Run `python -m demo.record --submission demo/new-submission` with FFmpeg on your path and a destination that does not exist yet. On Windows the recorder defaults to installed Chrome. Set `INTENTDIFF_BROWSER_CHANNEL` to `msedge` for Edge. The MP4 has on-screen captions and no voice-over.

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
