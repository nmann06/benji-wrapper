# Benji window 2.0: options beyond a terminal app

Research notes, 2026-12-07. The goal for 2.0: faster, better looking, artifacts shown inside
the window, replying to something in an artifact without copy-pasting, and fast and reliable
above all.

## Where 1.0 stands

The current window (`benji_code/`) is a Textual app that runs `claude -p` with stream-json in
and out (`engine.py`) and draws the conversation itself. Its limits come from the terminal:

- **Drawing cost.** Every message is a widget. A long conversation means thousands of widgets
  to lay out on resize and scroll. 1.0 now draws only the last 20 messages and loads older
  ones on demand (see "Long conversations" in the README), but a terminal will never scroll
  smoothly through rich content the way a browser does.
- **No artifacts.** A terminal can't render HTML, charts or interactive pages. The best it can
  do is open them in a browser, which then can't talk back to the conversation.
- **Look.** Fonts, images, proportional text, real tables and colour are all limited by the
  terminal emulator. The Windows laptop shows it differently from hyde.
- **Over ssh it's tmux.** That's reliable but clumsy, and there's no phone access.

Everything that makes Benji's window Benji's lives outside the terminal and carries over to
any front-end: the persona, the window tools (`say`, usage plan, find/open conversations,
manager mode), the archive and the usage budget. The terminal is the replaceable part.

## The options

### A. Keep Textual and polish it
- **Fast:** fine once only the visible messages are drawn (done in 1.0).
- **Looks:** capped by the terminal.
- **Artifacts:** no. At most a link that opens a browser tab.
- **Reply in an artifact:** no.
- **Reliable:** yes, as reliable as now.
- **Effort:** low.

**Verdict:** the right thing for ssh and quick use. It can't meet the artifact goals.

### B. A web app served by hyde (recommended core)
A small server on hyde (aiohttp or FastAPI, like the Panel) owns the `claude` processes and
streams their events to a browser page over a WebSocket. The page draws the conversation.
You open it from any device over Tailscale: hyde, the Windows laptop, the phone.

- **Fast:** yes. Text deltas stream straight to the page. A virtualized list (only on-screen
  messages in the DOM, e.g. TanStack Virtual or react-virtuoso) keeps a 2,000-message
  conversation as quick as a 20-message one. Markdown is rendered incrementally while it
  streams.
- **Looks:** anything CSS can do: proper fonts, code highlighting, images, tables, KaTeX for
  maths (useful for EE work), and light and dark themes.
- **Artifacts:** yes. Each one is rendered in a sandboxed `<iframe>` (`sandbox="allow-scripts"`,
  no same-origin access, a strict CSP, served from a separate origin or `srcdoc`) in a side
  pane or inline. The same isolation the Claude apps use.
- **Reply in an artifact:** yes, via a small `postMessage` bridge (see below).
- **Reliable:** the session lives on hyde, not in the tab. Close the laptop, open the phone,
  and you're back in the same running turn, as `benji attach` does today but without tmux.
- **Effort:** medium. The engine, persona, window tools and archive move over almost
  unchanged; the drawing is new.

### C. B inside a desktop shell (Tauri 2, or Electron)
The same web front-end in a native window. You get a global hotkey to summon it, a tray icon,
native notifications, window memory and an `.exe`/AppImage that starts like an app.

- **Tauri 2:** small (about 8 MB against Electron's 150 MB, per community write-ups), with a
  Rust core that can spawn the CLI. It uses the system webview: WebView2 on Windows (good)
  and WebKitGTK on Linux (slower and less consistent).
- **Electron:** the same Chromium everywhere, more mature, with node-pty if a terminal pane is
  ever wanted, but heavy.
- **Verdict:** worth it after B works. Tauri for the Windows laptop. On hyde a browser
  window in app mode (`chromium --app=http://localhost:PORT`) gets 90% of the way for free.

### D. The official Claude apps (Claude Code desktop, claude.ai)
Claude Code itself now has artifacts, with live shareable pages, and the desktop app shares
settings with the CLI. Benji's MCP connector already works in claude.ai.

- **Looks and artifacts:** the best available, and maintained by Anthropic.
- **Benji's window features:** the persona can go in a CLAUDE.md or output style, and the
  window tools (`say`, usage plan, conversations) could become an MCP server. Manager mode,
  the budget line, keep-going, the stop-at limits and the exact look don't carry over.
- **Reliability:** depends on Anthropic's app. Bug trackers show artifact rendering problems
  (postMessage origin mismatches leaving published artifacts blank, and a regression of it).
- **Verdict:** a good fallback, and worth turning the window tools into a stand-alone MCP
  server either way, since that serves B and D both. But you lose control of the parts that
  make the window Benji's.

### E. Discord (already Benji's chat)
Discord Activities can embed web apps, but the effort is high, the rendering is limited, and
it's tied to Discord's rules. Not recommended for the window; keep Discord for quick Benji
chat.

### F. A phone app
B as an installable PWA (manifest plus service worker) covers the phone with no app store.
A native app isn't worth it.

## Recommendation

Build B, then wrap it with C (Tauri) for the Windows laptop. Keep A for ssh. Split the
window tools into an MCP server along the way, so D stays open as a fallback.

### Architecture sketch

```
hyde
 └─ benji-window server (Python, aiohttp; a systemd user service like benji-panel)
     ├─ sessions: one `claude -p --input-format stream-json --output-format stream-json`
     │   per open conversation (engine.py as is), kept running between turns
     ├─ window tools MCP (say, usage plan, find/open conversation, manager) - from app.py
     ├─ archive / usage / budget / persona - unchanged modules
     └─ WebSocket /ws/<session>: events out (deltas, tool calls, results), prompts in
browser / Tauri / PWA (Tailscale only, like the Panel)
 ├─ virtualized message list; markdown + code + KaTeX; tool calls collapsed
 ├─ composer (queue while busy, /commands, file drop -> upload to hyde)
 └─ artifact pane: sandboxed iframes + reply bridge
```

### Replying inside an artifact without copy-paste
1. The host page injects a small script into every artifact it renders (inside the
   sandbox). Selecting text shows a floating "Reply" button. Interactive artifacts can
   call `benji.reply(data)` directly: a quiz answering itself, a form submitting values, a
   chart point clicked.
2. The script calls `parent.postMessage({type: "benji-reply", artifact, selection, data}, HOST_ORIGIN)`.
3. The host checks `event.source` is that artifact's iframe and `event.origin` is the
   artifact origin. It then drops a quote block into the composer ("> selected text",
   tagged with the artifact's name), or sends a `data` payload straight as the next prompt
   if the artifact asked to submit.
4. The prompt reaches Claude with the artifact's id, so it knows which artifact and which
   part is meant. Artifacts are versioned files on hyde, so Claude can edit them and the
   pane reloads.
5. Messages from artifacts are treated as untrusted input (shown to the owner first unless
   they pressed the button themselves), the same rule as text from emails.

### Speed budget
- **Keystroke to prompt sent:** under 50 ms (a WebSocket on Tailscale; local on hyde).
- **First token:** set by the API, as now. Keep the `claude` process warm between turns.
- **Opening a 1,000-message conversation:** under 300 ms. Send the last 30 messages
  first and page older ones in on scroll, the same rule as 1.0's 20-message cap.
- **Reconnect after sleep:** under 1 s. The server replays events since the last one the
  page saw (each event numbered).

### Plan
1. Move the engine and window tools out of `app.py` into a headless session manager that
   both the Textual app and the server use. 1.0 keeps working the whole time.
2. Web front-end: message list, composer, tool-call display, conversation list, usage line.
3. Artifacts pane and reply bridge.
4. PWA manifest (phone), then a Tauri build for Windows (`benji --update` installs it).
5. Retire tmux for remote use once the web window is trusted.

## Sources
- Community desktop clients on the Agent SDK and stream-json: [claude-agent-desktop](https://github.com/pheuter/claude-agent-desktop),
  [stream-json custom UI](https://docs.bswen.com/blog/2026-03-21-stream-json-custom-ui-claude-code),
  [Tauri desktop client write-up](https://dev.to/timexingxin/building-a-desktop-client-for-an-ai-coding-agent-147n),
  [Electron vs Tauri for artifact apps](https://apidog.com/id/blog/claude-artifact-apps-vs-electron-tauri/)
- Claude Code artifacts: [announcement](https://claude.com/blog/artifacts-in-claude-code),
  [docs](https://code.claude.com/docs/en/artifacts.md), [desktop docs](https://code.claude.com/docs/en/desktop.md)
- Artifact iframe/postMessage problems: [#42064](https://claudeissues.com/issue/42064-bug-published-artifacts-show-blank-screen-postmessage-origin-mismatch-app-localh),
  [#82488](https://claudeissues.com/issue/82488-published-artifacts-render-blank-again-possible-regression-of-42064-postmessage),
  [#87275](https://claudeissues.com/issue/87275-claude-code-cannot-read-claude-ai-artifact-links-sandboxed-frame-blocks-text-ext)
