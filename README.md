# Phone Desk

Phone Desk displays a trusted iPhone at http://127.0.0.1:8766. The selected phone's USB identifier binds the display and gesture session.

## Start

Connect the unlocked phone over USB and trust this Mac. Run `./start.command` and refresh the dashboard. Use Python 3.12 with the dependencies in `requirements.txt`. The CoreDevice adapter relies on the stream parser in pymobiledevice3 11.3.1.

Run only one video server per iPhone. If PLO Desk is running on port 8767, its server can compete with Phone Desk for the display stream even after you close its browser tab.

**iOS 27 and later** require Developer Mode and a mounted developer disk image. When DisplayService is missing, Phone Desk checks the selected paired USB phone and mounts the image from `~/.pymobiledevice3/Xcode_iOS_DDI_Personalized/` if needed. The cache must contain `Image.dmg`, `BuildManifest.plist` and `Image.trustcache`. Apple may need to issue a personalization ticket. If the cache is missing or incompatible, prepare the phone in Xcode. After three consecutive timeouts Phone Desk checks that another developer service responds while DisplayService still times out. Only then can it remount a matching cached image with a valid personalization ticket on the device. This can interrupt other developer sessions on that iPhone. The check runs at most once every five minutes per connection.

The preview uses live HEVC video through WebCodecs. Use a browser with HEVC support. On a still screen, iOS may stop sending pictures. Phone Desk keeps the preview live while fresh RTCP sender reports confirm all packets arrived, the last picture is complete and the browser has drawn it. After 75 seconds without a new picture, the server retries video.

During a swipe, the encoder can change resolution without changing its HEVC headers. Phone Desk checks each predicted picture against the keyframe’s dimensions and checks for skipped picture numbers. If either check fails, the preview holds the last good picture and blocks input until a new keyframe arrives.

 The browser checks predicted frames for unusually strong block edges on both axes. If two in a row look damaged, it requests a fresh keyframe over the same socket. These requests are limited to one every three seconds across viewers. A paused preview blocks input until new video arrives. Phone Desk skips pictures that depend on a detected missing frame, requests a clean keyframe on loss or a stall, retries video on the same tunnel, then reconnects if necessary. After one second without frames or a valid idle report, Phone Desk requests one keyframe for that gap. A display startup timeout gets one retry on the current USB tunnel within the original deadline. If that fails, the dashboard identifies whether the timeout was opening the USB tunnel, starting the display service, or waiting for the first video keyframe.

Home, tap and drag share the active tunnel. Taps and drags reuse a monitored touchscreen connection. After 60 seconds of inactivity, the next gesture opens a fresh connection. The time shown after a gesture measures the request through the brief disconnect check after release, including the drag duration. Check the preview for the app’s response. Phone Desk never retries a gesture after attempting contact. For multiple iOS 27 devices use `PHONE_DESK_TUNNEL=native ./start.command` on macOS because the userspace library supports one device per process.

**Earlier iOS versions** use CoreMediaIO and AVFoundation. Allow Camera access for the launching Mac process. The helper reads verified associations from `build/capture-bindings.json`. Phone Desk can open a paired USB tunnel for input when tunneld is absent. Home uses a separate button service. Some phones require iOS 27 or later for remote taps and drags even when the wired preview works.

The launcher needs Swift and Python with the packages in requirements.txt. For a physical phone, give instructions in the active Codex chat and use browser control on the live dashboard. The local server streams the preview to the browser. Browser clicks and drags use the selected phone’s USB input connection. The sandbox has its own local demo agent.

Run the checks with `python3 -m unittest discover -v -s tests` and `node --test tests/*.cjs`.

Keep the launcher open. It automatically reloads changes to the Python server, agent instructions, and Swift capture helper. A reload ends active agent tasks. Refresh the browser to pick up dashboard UI changes.

## Accounts and reels

Under Devices, choose a phone. In Accounts, save an app and handle for each account. Choose the account that is open on the phone. The selection is a local label and does not sign in or switch accounts in the app.

Adding or selecting an account starts automatic counting. Use **Pause tracking** when you leave the feed and **Resume tracking** to start again. The selected account and pause setting persist across reconnects and server restarts.

**View all phones** shows live previews, account totals and saved offline devices. Click a preview to control that phone. Keep this view open and visible to detect scrolling directly on multiple phones. In the single-phone view only the displayed preview is analyzed. The browser compares tiny grayscale samples of live frames locally and sends a count when it detects a large upward movement. The counter stores no pictures. This is an estimate. Fast transitions may be missed, and other upward movement can count. It cannot verify the app, account or watch time.

Phone Desk also counts successful upward drags sent through its controls that cover at least 15% of the screen height and are predominantly vertical. Standalone USB helpers using `server.hid_input.send_gesture` report successful predominantly upward drags of at least 5% of screen height to the local server. These reports share a 0.8-second duplicate window with motion detection, so they can be counted even without a browser preview. They appear as motion events in SQLite. The server must be running with a live preview source and the correct account selected. A failed counting request never replays the gesture. The sandbox is excluded from the overview and counts only on its Shorts screen.

Use **+** or **−** to correct today's total. Daily history shows the last 30 days with entries, using the Mac's local date.

Phone Desk stores account labels, the selected account and dated reel changes in the accounts and reel_events tables of `build/history.sqlite`. Each device, platform and handle has separate counts. Keep a backup of this file before clearing the build folder. Do not enter passwords.
