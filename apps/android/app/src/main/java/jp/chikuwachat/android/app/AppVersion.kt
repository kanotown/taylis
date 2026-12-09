package jp.chikuwachat.android.app

import jp.chikuwachat.android.BuildConfig

/**
 * This app's version: versionName and versionCode. The device row's `app_version` is 「1.1.3 (63)」 — sent at sign-in and
 * once per session start to each workspace, so 「ログイン中の端末」 shows what each phone runs after an update
 * (PUSH_NOTIFICATIONS.md §3) — and the bottom of 自分 reads 「Taylis 1.1.3（ビルド 63）」.
 */
object AppVersion {
    val name: String get() = BuildConfig.VERSION_NAME
    val code: Int get() = BuildConfig.VERSION_CODE

    /** The device's `app_version`: 「1.1.3 (63)」. */
    fun device(name: String = this.name, code: Int = this.code): String = "$name ($code)"
}
