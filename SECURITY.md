# Security

## Supported versions

| Version | Supported |
|---|---|
| 2.3.x | Yes |
| 2.2.x and older | No, please update |

## Report a problem

Use **Security → Report a vulnerability** in this repository. If the button is not there, open an issue that only says that you want to report a security problem, without details, and wait for a private channel.

Useful in a report: the command or file, the smallest plan or input that shows it, what you expected and what happened. Please send no private media and no passwords.

## What the program does with your data

Eyecanndy Studio runs on your computer. It has no account, no telemetry and no server, and it sends no video, sound or text anywhere.

It uses the network only when you install it or start one of these:

| When | What is loaded | Checked by |
|---|---|---|
| `pipx`/`pip install`, `scripts/install.sh` | the package, Playwright 1.63.0 and its Chromium | version |
| `eyecanndy fetch-faces` | the YuNet face model | SHA-256 |
| first `autoedit` of a talking-head clip | a Whisper speech model and the `u2net_human_seg` matte model | the libraries that load them; we pin no version |

**Files it leaves on your computer.** `~/.eyecanndy` (or the folder in `EYECANNDY_HOME`) holds the settings, the renderer and the face model. A pointer to the last Resolve export is always in `~/.eyecanndy`, where the script inside Resolve looks for it. Output folders hold frames, the words that were recognised, and reports. Many of these files contain full paths of your computer. Look at them before you send a folder to someone.

## Limits it keeps

A plan, listing, receipt or word file can come from someone else, so it is treated as untrusted:

- The renderer loads only files below the work folder and the plan's folder. It blocks every other address, new windows, downloads, service workers and WebSockets. Links that lead out of these folders are refused.
- Numbers from a plan or receipt are checked before they reach the page, a filter or a command. Programs are started without a shell.
- `autoedit`, `autocut` and `resolve` refuse a folder with files that they would replace and did not make. Clean-up deletes only results of an earlier run.
- Pages it writes escape all text and carry a Content-Security-Policy `meta` tag that allows no foreign address. The review page, the preset library and the renderer's own page need inline scripts, so that policy is a second line, not the first.

Music is the exception: it may come from anywhere on your disk. The report names the file that was used.

`eyecanndy analyze` can start `rea-video`, a separate program that you install yourself. It gets your environment without every variable whose name contains KEY, TOKEN, SECRET, PASS, CREDENTIAL, AUTH or COOKIE, without the usual cloud account variables, and without addresses that contain a login. Apart from that it runs with your rights, like any program.

## Outside these limits

FFmpeg and Chromium open the video files you give them. Keep both up to date, and check files from strangers in a container or a virtual machine.

The flash check is a screening aid. A pass is no proof that a video is safe for everyone.
