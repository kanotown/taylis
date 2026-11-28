//! The composer's microphone button (M194, docs/MOBILE_UI.md §31): it starts the operating system's own dictation, and
//! the words go into the message field the page has just focused, as if typed. Taylis records and sends no audio; the
//! OS listens, and its settings decide where the speech is recognised.
//!
//! - macOS: `[NSApp sendAction:@selector(startDictation:) to:nil from:nil]` on the main thread, the action of Edit →
//!   「音声入力を開始」 (and of the fn / 🎤 key). NSApplication answers it; the dictation input method then writes into the
//!   first responder, the WKWebView, which hands the text to the focused field. With dictation off in System Settings,
//!   macOS asks whether to turn it on (its own prompt, from DictationIM: tried in a WKWebView probe, 2026-11-28).
//! - Windows: Win+H (voice typing) pressed with SendInput. Windows opens its voice typing bar for the focused field.
//! - Elsewhere (Linux): an error. The page shows the button only in the macOS and Windows app (src/platform/dictation.ts).
//!
//! Only while our window is in front: the shortcut goes to whatever has the keyboard, and dictation into another app's
//! window is not what the button means.

use tauri::WebviewWindow;

#[tauri::command]
pub async fn dictation_start(window: WebviewWindow) -> Result<(), String> {
    if !in_front(&window)? {
        return Err("the window is not in front".to_owned());
    }
    start(&window).await
}

/// macOS: the key window (the WKWebView is its first responder after the click).
#[cfg(not(windows))]
fn in_front(window: &WebviewWindow) -> Result<bool, String> {
    window.is_focused().map_err(|e| e.to_string())
}

/// Windows: the foreground window. Not `is_focused`: tao counts the window as unfocused while the keyboard is in
/// WebView2's own child window, which is where it is after a click on the page.
#[cfg(windows)]
fn in_front(window: &WebviewWindow) -> Result<bool, String> {
    use windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow;

    let ours = window.hwnd().map_err(|e| e.to_string())?;
    // SAFETY: no arguments; a window handle or null.
    Ok(unsafe { GetForegroundWindow() } == ours)
}

#[cfg(target_os = "macos")]
async fn start(window: &WebviewWindow) -> Result<(), String> {
    use std::sync::mpsc;

    let (tx, rx) = mpsc::channel();
    window
        .run_on_main_thread(move || {
            let _ = tx.send(send_start_dictation());
        })
        .map_err(|e| e.to_string())?;
    // Off the async runtime's threads, as mac_notify::wait does.
    let handled = tauri::async_runtime::spawn_blocking(move || rx.recv())
        .await
        .map_err(|e| e.to_string())?
        .map_err(|_| "the main thread did not answer".to_owned())?;
    if handled {
        Ok(())
    } else {
        Err("nothing answered startDictation:".to_owned())
    }
}

/// On the main thread: what the Edit menu's 「音声入力を開始」 sends, to the key window's responder chain. True when a
/// responder took it (NSApplication does).
#[cfg(target_os = "macos")]
fn send_start_dictation() -> bool {
    use objc2::runtime::AnyObject;
    use objc2::{class, msg_send, sel};

    // SAFETY: called on the main thread (run_on_main_thread); sharedApplication exists once Tauri runs, and
    // sendAction:to:from: takes a selector and two nullable objects.
    unsafe {
        let app: *mut AnyObject = msg_send![class!(NSApplication), sharedApplication];
        if app.is_null() {
            return false;
        }
        let none: *mut AnyObject = std::ptr::null_mut();
        msg_send![app, sendAction: sel!(startDictation:), to: none, from: none]
    }
}

#[cfg(windows)]
async fn start(_window: &WebviewWindow) -> Result<(), String> {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYBD_EVENT_FLAGS, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP,
        VIRTUAL_KEY, VK_H, VK_LWIN,
    };

    let key = |vk: VIRTUAL_KEY, flags: KEYBD_EVENT_FLAGS| INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: vk, wScan: 0, dwFlags: flags, time: 0, dwExtraInfo: 0 } },
    };
    // The left Windows key is an extended key, as a keyboard sends it.
    let inputs = [
        key(VK_LWIN, KEYEVENTF_EXTENDEDKEY),
        key(VK_H, KEYBD_EVENT_FLAGS(0)),
        key(VK_H, KEYEVENTF_KEYUP),
        key(VK_LWIN, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP),
    ];
    let size = std::mem::size_of::<INPUT>() as i32;
    // SAFETY: plain keyboard events, with INPUT's own size.
    let sent = unsafe { SendInput(&inputs, size) } as usize;
    if sent == inputs.len() {
        return Ok(());
    }
    let error = std::io::Error::last_os_error();
    if sent > 0 {
        // Never leave the Windows key down when only part went in.
        // SAFETY: as above.
        unsafe { SendInput(&inputs[3..], size) };
    }
    Err(format!("SendInput: {error}"))
}

#[cfg(not(any(target_os = "macos", windows)))]
async fn start(_window: &WebviewWindow) -> Result<(), String> {
    Err("dictation is not available here".to_owned())
}
