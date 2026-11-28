//! Tauri shell: SQLite (tauri-plugin-sql), notifications, the system browser for external links
//! (tauri-plugin-opener), the OS credential store, and the `chikuwachat://` deep link that Google sign-in returns
//! through (tauri-plugin-deep-link, docs/SSO.md §6; the page reads the URL, this side only brings the window up).
//! Refresh tokens never touch the file system: they live in Keychain / Credential Manager.
//! In-app updates: tauri-plugin-updater (kanotown/taylis' latest.json, tauri.conf.json plugins.updater) and
//! tauri-plugin-process (relaunch after installing); the page drives both (src/state/updates.ts).
//! Notifications: `native_notification_*` in the macOS app bundle (UNUserNotificationCenter, so that they appear while
//! Taylis is frontmost too: mac_notify.rs) and on Windows (WinRT toasts whose click brings the window up: win_notify.rs);
//! tauri-plugin-notification elsewhere (Linux, `tauri dev` on macOS). Either native path reports a click to the page as
//! `notification-clicked` with the notification's id.
//! Closing the window keeps the app running (the Dock on macOS, the notification area on Windows) unless the reader
//! turned that off; quitting is ⌘Q / the tray's 「終了」 (background.rs).
//! A saved download is marked as from the internet (downloads.rs: Windows' Zone.Identifier, macOS' quarantine).
//! The composer's microphone starts the OS's own dictation (dictation.rs: macOS' startDictation:, Windows' Win+H).

use keyring::{Entry, Error as KeyringError};
use tauri::{AppHandle, Manager};
use tauri_plugin_deep_link::DeepLinkExt;

mod background;
mod dictation;
mod downloads;
mod local_store;
mod navigation;
#[cfg(target_os = "macos")]
mod mac_notify;
#[cfg(any(target_os = "macos", windows))]
mod notify_avatar;
#[cfg(windows)]
mod win_notify;

const SERVICE: &str = "jp.chikuwachat.desktop";

fn entry(account: &str) -> Result<Entry, String> {
    Entry::new(SERVICE, account).map_err(|e| e.to_string())
}

#[tauri::command]
fn secret_get(account: String) -> Result<Option<String>, String> {
    match entry(&account)?.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(KeyringError::NoEntry) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
fn secret_set(account: String, value: String) -> Result<(), String> {
    entry(&account)?.set_password(&value).map_err(|e| e.to_string())
}

#[tauri::command]
fn secret_delete(account: String) -> Result<(), String> {
    match entry(&account)?.delete_credential() {
        Ok(()) | Err(KeyringError::NoEntry) => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

/// "granted" / "denied" / "default" from the OS, or "unavailable" where the page uses tauri-plugin-notification
/// (Linux, and `tauri dev` on macOS, which runs outside an app bundle). Windows has no permission prompt for toasts
/// (they are switched off in the system's settings, if at all): "granted", as the plugin said there.
#[tauri::command]
async fn native_notification_permission() -> Result<String, String> {
    #[cfg(target_os = "macos")]
    if mac_notify::available() {
        return mac_notify::permission().await;
    }
    Ok(if cfg!(windows) { "granted" } else { "unavailable" }.to_owned())
}

/// Ask the OS (its prompt the first time) and say what was decided; "unavailable" as above.
#[tauri::command]
async fn native_notification_request() -> Result<String, String> {
    #[cfg(target_os = "macos")]
    if mac_notify::available() {
        return mac_notify::request_permission().await;
    }
    Ok(if cfg!(windows) { "granted" } else { "unavailable" }.to_owned())
}

/// Who a message notification is from (docs/PUSH_NOTIFICATIONS.md §9.1): the sender's picture (PNG bytes the page drew,
/// 128 px: the profile picture or the default initials avatar) shows as the notification's main image — on macOS as a
/// communication notification (the picture large, Taylis' icon small at its corner) where the app is entitled to, else
/// as an attachment; on Windows as the toast's logo, cropped to a circle.
#[derive(serde::Deserialize)]
#[serde(rename_all = "camelCase")]
// Windows reads only the name and the picture; elsewhere it is not read at all.
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub(crate) struct NotificationPerson {
    /// The sender's user id.
    pub id: String,
    pub name: String,
    /// The conversation (channel id): macOS keeps a conversation's notifications together.
    pub conversation_id: String,
    /// A channel's or group DM's title; None for a 1:1 DM.
    pub group_name: Option<String>,
    /// The message text alone (the body without 「名前: 」): a communication notification names the sender itself.
    pub text: String,
    /// Names the picture (server, user, version / initials): one cached file per key (notify_avatar.rs).
    pub avatar_key: Option<String>,
    pub avatar_png: Option<Vec<u8>>,
}

/// Show a notification (only called after the permission said it is not "unavailable").
#[tauri::command]
fn native_notification_send(app: AppHandle, id: String, title: String, body: String, person: Option<NotificationPerson>) -> Result<(), String> {
    // The epoch it was asked in: a sign-out that comes before it is shown drops it (notify_avatar::while_current).
    #[cfg(any(target_os = "macos", windows))]
    let epoch = notify_avatar::current_epoch();
    #[cfg(target_os = "macos")]
    if mac_notify::available() {
        mac_notify::send(&app, epoch, id, title, body, person);
        return Ok(());
    }
    #[cfg(windows)]
    {
        win_notify::send(&app, epoch, Some(id), title, body, person);
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = (app, id, title, body, person);
        Err("native notifications are not available here".to_owned())
    }
}

/// Sign-out: remove our delivered notifications (nothing to do where they are not native; on Windows the toasts stay in
/// the Action Center, as with the plugin, and a click on one after sign-out only brings the window up) and the senders'
/// pictures kept for them (notify_avatar.rs). Ends the notification epoch first: a send still on its way neither shows
/// nor writes its picture afterwards.
#[tauri::command]
fn native_notification_clear(app: AppHandle) {
    #[cfg(any(target_os = "macos", windows))]
    notify_avatar::end_epoch(|| {
        #[cfg(target_os = "macos")]
        if mac_notify::available() {
            mac_notify::clear();
        }
        notify_avatar::clear(&app);
    });
    #[cfg(not(any(target_os = "macos", windows)))]
    let _ = app;
}

/// The computer's own name for the device list (「ログイン中の端末」, the test notification's list): macOS's Computer
/// Name (System Settings → General → About), Windows' COMPUTERNAME, Linux's hostname. None when it cannot be read;
/// the page then says just "Mac" / "Windows" (src/platform/deviceName.ts). The WebView's navigator.platform says
/// "MacIntel" on every Mac, Apple silicon too.
#[tauri::command]
async fn computer_name() -> Option<String> {
    #[cfg(target_os = "macos")]
    let name = std::process::Command::new("/usr/sbin/scutil")
        .args(["--get", "ComputerName"])
        .output()
        .ok()
        .filter(|out| out.status.success())
        .and_then(|out| String::from_utf8(out.stdout).ok());
    #[cfg(windows)]
    let name = std::env::var("COMPUTERNAME").ok();
    #[cfg(not(any(target_os = "macos", windows)))]
    let name = std::fs::read_to_string("/etc/hostname").ok();
    name.map(|n| n.trim().to_owned()).filter(|n| !n.is_empty())
}

/// The browser handed a link back, the app was launched again, the Dock icon / tray icon / a notification was clicked:
/// the main window comes to the front (it may have been hidden by closing it, background.rs).
pub(crate) fn show_main_window(app: &AppHandle) {
    // A full-screen window's close hides the whole app (background.rs): unhide it first.
    #[cfg(target_os = "macos")]
    if let Err(err) = app.show() {
        eprintln!("could not unhide the app: {err}");
    }
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    for (what, result) in [("unminimize", window.unminimize()), ("show", window.show()), ("focus", window.set_focus())] {
        if let Err(err) = result {
            eprintln!("could not {what} the main window: {err}");
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default();
    // Windows / Linux start a second process for a deep link; it hands its arguments (the URL) to this one and exits.
    // First plugin, as its docs ask. The "deep-link" feature passes the URL on as a deep-link event.
    #[cfg(any(windows, target_os = "linux"))]
    let builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main_window(app)));
    builder
        // The window never leaves the app: links, dropped links and script that would load another page (navigation.rs).
        .plugin(navigation::init())
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_sql::Builder::default().build())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        // After fs (it restores the fs scope): the drive's uploads resume from the picked paths after a restart.
        .plugin(tauri_plugin_persisted_scope::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .on_window_event(background::on_window_event)
        .setup(|app| {
            background::setup(app)?;
            // Installers register the scheme (tauri.conf.json plugins.deep-link); a development build registers
            // itself so the link can be tried without installing (Windows / Linux; macOS needs the app bundle).
            #[cfg(all(debug_assertions, any(windows, target_os = "linux")))]
            app.deep_link().register_all()?;
            #[cfg(target_os = "macos")]
            mac_notify::init(app.handle());
            let handle = app.handle().clone();
            app.deep_link().on_open_url(move |_event| show_main_window(&handle));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            secret_get,
            secret_set,
            secret_delete,
            native_notification_permission,
            native_notification_request,
            native_notification_send,
            native_notification_clear,
            computer_name,
            dictation::dictation_start,
            downloads::download_mark,
            local_store::local_store_open,
            background::background_get,
            background::background_set,
            background::shell_labels_set
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        // Exit requests (⌘Q, the tray's 「終了」, the updater's restart) are left alone: only a window's close is held
        // back (background.rs), so quitting always quits.
        .run(|_app, _event| {
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { .. } = _event {
                background::on_reopen(_app);
            }
        });
}
