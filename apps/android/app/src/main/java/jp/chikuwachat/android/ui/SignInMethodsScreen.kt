package jp.chikuwachat.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.outlined.AccountCircle
import androidx.compose.material.icons.outlined.Key
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.IdentityOut
import jp.chikuwachat.android.api.ProviderMethod
import jp.chikuwachat.android.api.SignInMethodsOut
import jp.chikuwachat.android.api.TotpStatusOut
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.app.GoogleButtonText
import jp.chikuwachat.android.app.SignInChange
import jp.chikuwachat.android.app.SignInMethods
import jp.chikuwachat.android.app.SignInNote
import jp.chikuwachat.android.app.SsoUse
import kotlinx.coroutines.launch

/**
 * M217 (docs/SIGN_IN.md §9.3): 「自分」→「アカウント」→「ログイン方法」. The password (set, change, remove), two-factor
 * authentication (the password's only), the linked Google and Apple accounts (Apple: shown and unlinked only, §7), and
 * 「Google アカウントを連携」. A change needs the 10-minute re-authentication (POST /auth/reauth: the password and code, or
 * Google in the browser); the last usable method is greyed out. A server before M214 (404) gets the screen as it was:
 * the password and two-factor authentication.
 */
@Composable
fun SignInMethodsScreen(controller: AppController, onOpen: (SettingsPage) -> Unit) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var methods by remember { mutableStateOf<SignInMethodsOut?>(null) }
    var legacy by remember { mutableStateOf(false) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var google by remember { mutableStateOf<ProviderMethod?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var note by remember { mutableStateOf<SignInNote?>(null) }
    var busy by remember { mutableStateOf(false) }
    var reauth by remember { mutableStateOf<SignInMethods.ReauthChoices?>(null) }
    var unlinking by remember { mutableStateOf<IdentityOut?>(null) }
    var settingPassword by rememberSaveable { mutableStateOf(false) }
    var removingPassword by rememberSaveable { mutableStateOf(false) }
    var appleUnlinked by rememberSaveable { mutableStateOf(false) }
    var linkAfterReauth by rememberSaveable { mutableStateOf(false) }

    LaunchedEffect(reload, controller.signInMethodsVersion) {
        loadError = null
        controller.signInMethods()
            .onSuccess { methods = it; legacy = false }
            .onFailure { e -> if (e is ApiException.Api && e.status == 404) legacy = true else loadError = controller.describe(e) }
        if (google == null && !legacy) google = controller.activeAuthMethods()?.google
    }
    // What the browser's return did (a link, a failed re-authentication) shows here, once.
    controller.signInMethodsMessage?.let { incoming ->
        LaunchedEffect(incoming) { note = incoming; controller.signInMethodsMessage = null }
    }

    fun startGoogle(use: SsoUse) {
        scope.launch {
            val url = controller.beginSessionGoogle(use) ?: return@launch
            if (!openSignInPage(context, url)) controller.claimNotOpened(use)
        }
    }

    fun perform(change: SignInChange) {
        if (change is SignInChange.LinkGoogle) { startGoogle(SsoUse.LINK); return }
        scope.launch {
            busy = true; note = null
            val result = when (change) {
                is SignInChange.Unlink -> controller.unlinkIdentity(change.identity.id)
                is SignInChange.SetPassword -> controller.setPassword(change.password)
                else -> Result.success(Unit)
            }
            busy = false
            result.onSuccess {
                note = SignInNote(
                    when (change) {
                        is SignInChange.Unlink -> L10n.str(R.string.sign_in_unlinked, SignInMethods.accountLabel(change.identity.provider, change.identity.email, change.identity.isPrivateEmail))
                        else -> L10n.str(R.string.sign_in_password_was_set)
                    },
                )
                if (change is SignInChange.Unlink && change.identity.provider == SignInMethods.APPLE) appleUnlinked = true
                reload += 1
            }.onFailure { e ->
                val again = SignInMethods.reauthAfter(e, methods)
                if (again != null) {
                    controller.pendingSignInChange = change
                    reauth = again
                } else {
                    note = SignInNote(controller.describe(e), failure = true)
                    reload += 1 // 409 last_sign_in_method / 404 identity_not_found: the list as it is now
                }
            }
        }
    }

    /** A change goes now, or once the re-authentication succeeds (the dialog, or Google in the browser). */
    fun run(change: SignInChange) {
        val current = methods ?: return
        when (val step = SignInMethods.next(change, current)) {
            SignInMethods.Step.Go -> perform(change)
            is SignInMethods.Step.Reauth -> { controller.pendingSignInChange = change; reauth = step.choices }
        }
    }

    fun reauthenticated() {
        val change = controller.pendingSignInChange ?: return
        controller.pendingSignInChange = null
        // Linking needs another trip to Google (for the account to add): said first, not opened at once.
        if (change is SignInChange.LinkGoogle) linkAfterReauth = true else perform(change)
    }

    // Google's re-authentication came back (MainActivity → the controller): the change waiting for it goes on.
    val seenReauth = remember { mutableIntStateOf(controller.reauthVersion) }
    LaunchedEffect(controller.reauthVersion) {
        if (controller.reauthVersion != seenReauth.intValue) {
            seenReauth.intValue = controller.reauthVersion
            reload += 1
            reauthenticated()
        }
    }

    Column(Modifier.fillMaxSize().imePadding().verticalScroll(rememberScrollState())) {
        Column(Modifier.widthIn(max = 680.dp).padding(horizontal = 20.dp, vertical = 12.dp)) {
            note?.let {
                Text(it.text, style = MaterialTheme.typography.bodyMedium, color = if (it.failure) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary, modifier = Modifier.padding(bottom = 8.dp))
            }
            val current = methods
            when {
                legacy -> LegacySection(controller, onOpen)
                current == null && loadError == null -> MethodsHint(stringResource(R.string.common_loading))
                current == null -> Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(loadError ?: "", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
                    TextButton(onClick = { reload += 1 }) { Text(stringResource(R.string.common_reload)) }
                }
                current != null -> {
                    MethodsSection(stringResource(R.string.common_password))
                    PasswordRow(
                        current, enabled = !busy,
                        onChange = { onOpen(SettingsPage.PASSWORD) },
                        onRemove = { removingPassword = true },
                        onSet = { settingPassword = true },
                    )
                    if (current.password.isSet) {
                        MethodsSection(stringResource(R.string.you_screens_two_factor_authentication))
                        TwoFactorRow(controller, reload) { reload += 1 }
                        MethodsHint(stringResource(R.string.sign_in_totp_note), Modifier.padding(top = 2.dp))
                    }
                    MethodsSection(stringResource(R.string.sign_in_linked_accounts))
                    val identities = SignInMethods.ordered(current.identities)
                    if (identities.isEmpty()) MethodsHint(stringResource(R.string.sign_in_no_linked_accounts))
                    identities.forEach { identity ->
                        IdentityRow(identity, canUnlink = SignInMethods.canUnlink(current, identity.id), enabled = !busy, onUnlink = { unlinking = identity })
                        HorizontalDivider()
                    }
                    if (SignInMethods.canLinkGoogle(google)) {
                        GoogleButton(
                            GoogleButtonText(stringResource(R.string.sign_in_link_google), null, organization = false),
                            enabled = !busy, modifier = Modifier.padding(top = 12.dp),
                        ) { run(SignInChange.LinkGoogle) }
                    }
                    if (SignInMethods.organizationOnly(current)) {
                        MethodsHint(stringResource(R.string.sign_in_organization_only_note), Modifier.padding(top = 12.dp))
                    }
                }
            }
        }
    }

    reauth?.let { choices ->
        ReauthDialog(
            controller, choices,
            onDismiss = { reauth = null; controller.pendingSignInChange = null },
            onDone = { reauth = null; reload += 1; reauthenticated() },
            onGoogle = { reauth = null; startGoogle(SsoUse.REAUTH) },
        )
    }
    unlinking?.let { identity ->
        val label = SignInMethods.accountLabel(identity.provider, identity.email, identity.isPrivateEmail)
        AlertDialog(
            onDismissRequest = { unlinking = null },
            title = { Text(stringResource(R.string.sign_in_unlink_title, label)) },
            text = {
                Text(stringResource(if (identity.provider == SignInMethods.APPLE) R.string.sign_in_unlink_apple_body else R.string.sign_in_unlink_body))
            },
            confirmButton = {
                TextButton(onClick = { unlinking = null; run(SignInChange.Unlink(identity)) }) {
                    Text(stringResource(R.string.sign_in_unlink), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = { unlinking = null }) { Text(stringResource(R.string.common_cancel)) } },
        )
    }
    if (settingPassword) {
        SetPasswordDialog(
            username = controller.store.me?.username ?: controller.me?.username ?: "",
            onDismiss = { settingPassword = false },
            onSet = { password -> settingPassword = false; run(SignInChange.SetPassword(password)) },
        )
    }
    if (removingPassword) {
        RemovePasswordDialog(
            controller, totp = methods?.password?.totp == true,
            onDismiss = { removingPassword = false },
            onRemoved = { removingPassword = false; note = SignInNote(L10n.str(R.string.sign_in_password_was_removed)); reload += 1 },
        )
    }
    if (appleUnlinked) {
        AlertDialog(
            onDismissRequest = { appleUnlinked = false },
            title = { Text(stringResource(R.string.sign_in_apple_unlinked_title)) },
            text = { Text(stringResource(R.string.sign_in_apple_stop_steps)) },
            confirmButton = { TextButton(onClick = { appleUnlinked = false }) { Text(stringResource(R.string.common_close)) } },
        )
    }
    if (linkAfterReauth) {
        AlertDialog(
            onDismissRequest = { linkAfterReauth = false },
            title = { Text(stringResource(R.string.sign_in_confirmed_title)) },
            text = { Text(stringResource(R.string.sign_in_link_continue_body)) },
            confirmButton = { TextButton(onClick = { linkAfterReauth = false; startGoogle(SsoUse.LINK) }) { Text(stringResource(R.string.sign_in_continue)) } },
            dismissButton = { TextButton(onClick = { linkAfterReauth = false }) { Text(stringResource(R.string.common_cancel)) } },
        )
    }
}

@Composable
private fun MethodsSection(text: String) {
    Text(
        text, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary,
        modifier = Modifier.padding(top = 16.dp, bottom = 6.dp).semantics { heading() },
    )
}

@Composable
private fun MethodsHint(text: String, modifier: Modifier = Modifier) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = modifier)
}

/** パスワード：設定済み（変更・削除）/ 未設定（パスワードを設定）. The last usable method cannot be removed. */
@Composable
private fun PasswordRow(methods: SignInMethodsOut, enabled: Boolean, onChange: () -> Unit, onRemove: () -> Unit, onSet: () -> Unit) {
    val set = methods.password.isSet
    Row(Modifier.fillMaxWidth().heightIn(min = TouchTarget.MIN), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Outlined.Key, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(
            stringResource(if (set) R.string.sign_in_password_is_set else R.string.sign_in_password_not_set),
            modifier = Modifier.weight(1f).padding(start = 16.dp),
        )
        if (set) {
            TextButton(onClick = onChange, enabled = enabled) { Text(stringResource(R.string.sign_in_change)) }
            TextButton(onClick = onRemove, enabled = enabled && SignInMethods.canRemovePassword(methods)) {
                Text(stringResource(R.string.sign_in_remove))
            }
        } else {
            TextButton(onClick = onSet, enabled = enabled) { Text(stringResource(R.string.sign_in_set_password)) }
        }
    }
    if (set && !SignInMethods.canRemovePassword(methods)) MethodsHint(stringResource(R.string.sign_in_last_method_hint))
}

/** A linked Google or Apple account: its address, 「組織」/「個人」, the last use; 「連携を解除」 unless it is the last way in. */
@Composable
private fun IdentityRow(identity: IdentityOut, canUnlink: Boolean, enabled: Boolean, onUnlink: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 64.dp).padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        if (identity.provider == SignInMethods.GOOGLE) {
            Image(painterResource(R.drawable.ic_google_g), contentDescription = null, modifier = Modifier.size(22.dp))
        } else {
            Icon(Icons.Outlined.AccountCircle, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Column(Modifier.weight(1f).padding(start = 16.dp)) {
            val kind = SignInMethods.kindLabel(identity)
            Text(listOfNotNull(SignInMethods.providerName(identity.provider), kind).joinToString(" · "))
            Text(SignInMethods.addressOf(identity.email, identity.isPrivateEmail), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            val used = identity.lastLoginAt?.let { stringResource(R.string.sign_in_last_used, YouSettings.lastUsedLabel(it)) }
                ?: stringResource(R.string.sign_in_never_used)
            MethodsHint(used)
            if (!identity.usable) MethodsHint(stringResource(R.string.sign_in_not_usable_here))
            if (!canUnlink) MethodsHint(stringResource(R.string.sign_in_last_method_hint))
        }
        TextButton(onClick = onUnlink, enabled = enabled && canUnlink) {
            Text(stringResource(R.string.sign_in_unlink), color = if (enabled && canUnlink) MaterialTheme.colorScheme.error else Color.Unspecified)
        }
    }
}

/** Two-factor authentication (M12i), the password's only: on / off with its setup and disable dialogs. */
@Composable
private fun TwoFactorRow(controller: AppController, reload: Int, onChanged: () -> Unit) {
    val scope = rememberCoroutineScope()
    var totp by remember { mutableStateOf<TotpStatusOut?>(null) }
    var dialog by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(reload) { totp = controller.totpStatus() }
    when (dialog) {
        "setup" -> TotpSetupDialog(controller, onDismiss = { dialog = null }, onEnabled = { dialog = null; scope.launch { totp = controller.totpStatus() }; onChanged() })
        "disable" -> TotpDisableDialog(controller, onDismiss = { dialog = null }, onDisabled = { dialog = null; scope.launch { totp = controller.totpStatus() }; onChanged() })
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        val status = totp
        Column(Modifier.weight(1f)) {
            Text(when { status == null -> stringResource(R.string.you_screens_checking); status.enabled -> stringResource(R.string.you_screens_on); else -> stringResource(R.string.you_screens_off) })
            if (status != null) MethodsHint(
                if (status.enabled) stringResource(R.string.you_screens_sign_in_asks_for_a_code, status.recoveryCodesLeft) else stringResource(R.string.you_screens_you_can_sign_in_with_just),
            )
        }
        if (status != null) TextButton(onClick = { dialog = if (status.enabled) "disable" else "setup" }) { Text(if (status.enabled) stringResource(R.string.common_turn_off) else stringResource(R.string.you_screens_turn_on)) }
    }
}

/** A server before M214: the password (its own screen) and two-factor authentication, or the Google-only note. */
@Composable
private fun LegacySection(controller: AppController, onOpen: (SettingsPage) -> Unit) {
    val hasPassword = (controller.store.me ?: controller.me)?.hasPassword != false
    if (hasPassword) {
        MethodsSection(stringResource(R.string.common_password))
        ListItem(
            headlineContent = { Text(stringResource(R.string.you_screens_change_password)) },
            trailingContent = { Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, contentDescription = null) },
            colors = ListItemDefaults.colors(containerColor = Color.Transparent),
            modifier = Modifier.fillMaxWidth().clickable { onOpen(SettingsPage.PASSWORD) },
        )
        MethodsSection(stringResource(R.string.you_screens_two_factor_authentication))
        TwoFactorRow(controller, 0) {}
    } else {
        MethodsHint(stringResource(R.string.you_screens_this_account_signs_in_with_google), Modifier.padding(top = 4.dp))
    }
}

/**
 * 「本人の確認」 (POST /auth/reauth): the password (and the code when the server asks), or Google in the browser. Apple is
 * the iPhone / iPad app's only: an account that proves itself with Apple alone is told to use it there.
 */
@Composable
private fun ReauthDialog(controller: AppController, choices: SignInMethods.ReauthChoices, onDismiss: () -> Unit, onDone: () -> Unit, onGoogle: () -> Unit) {
    val scope = rememberCoroutineScope()
    var password by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var needsCode by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(R.string.sign_in_reauth_title)) },
        text = {
            Column {
                when {
                    choices.appleOnly -> Text(stringResource(R.string.sign_in_reauth_apple_only), style = MaterialTheme.typography.bodyMedium)
                    choices.none -> Text(stringResource(R.string.sign_in_reauth_none), style = MaterialTheme.typography.bodyMedium)
                    else -> {
                        Text(stringResource(R.string.sign_in_reauth_body), style = MaterialTheme.typography.bodySmall)
                        if (choices.password) {
                            OutlinedTextField(password, { password = it }, label = { Text(stringResource(R.string.common_password)) }, singleLine = true,
                                visualTransformation = PasswordVisualTransformation(),
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                                modifier = Modifier.fillMaxWidth().padding(top = 8.dp))
                            if (needsCode) {
                                OutlinedTextField(code, { code = it }, label = { Text(stringResource(R.string.login_screen_6_digit_code_or_recovery_code)) }, singleLine = true,
                                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii),
                                    modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
                            }
                        }
                        if (choices.google) {
                            if (choices.password) MethodsHint(stringResource(R.string.login_screen_or), Modifier.padding(top = 10.dp).fillMaxWidth())
                            GoogleButton(
                                GoogleButtonText(stringResource(R.string.sign_in_continue_with_google), null, organization = false),
                                enabled = !busy, modifier = Modifier.padding(top = 8.dp), onClick = onGoogle,
                            )
                        }
                        error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp)) }
                    }
                }
            }
        },
        confirmButton = {
            if (choices.password) {
                TextButton(enabled = !busy && password.isNotEmpty() && (!needsCode || code.isNotBlank()), onClick = {
                    scope.launch {
                        busy = true; error = null
                        val result = controller.reauthWithPassword(password, if (needsCode) code else null)
                        busy = false
                        result.onSuccess { onDone() }.onFailure { e ->
                            val api = e as? ApiException.Api
                            if (api?.code == "totp_required" || api?.code == "invalid_totp") needsCode = true
                            error = api?.let { Totp.errorText(it.code) } ?: controller.describe(e)
                        }
                    }
                }) { Text(stringResource(R.string.sign_in_confirm)) }
            } else {
                // Google only (the browser does the rest): 「キャンセル」; nothing to do here (Apple only): 「閉じる」.
                TextButton(onClick = onDismiss) { Text(stringResource(if (choices.google) R.string.common_cancel else R.string.common_close)) }
            }
        },
        dismissButton = { if (choices.password) TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

/** 「パスワードを設定」 for an account without one: the new password twice (the server checks its own minimum). */
@Composable
private fun SetPasswordDialog(username: String, onDismiss: () -> Unit, onSet: (String) -> Unit) {
    var password by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    val hint = when {
        password.isNotEmpty() && password.length < PASSWORD_MIN_LENGTH -> stringResource(R.string.common_passwords_must_be_at_least_characters, PASSWORD_MIN_LENGTH)
        confirm.isNotEmpty() && confirm != password -> stringResource(R.string.common_the_passwords_dont_match)
        else -> null
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.sign_in_set_password)) },
        text = {
            Column {
                Text(stringResource(R.string.sign_in_set_password_body, username), style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(password, { password = it }, label = { Text(stringResource(R.string.invite_screen_password_at_least_characters, PASSWORD_MIN_LENGTH)) }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp))
                OutlinedTextField(confirm, { confirm = it }, label = { Text(stringResource(R.string.invite_screen_password_confirm)) }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
                hint?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 6.dp)) }
            }
        },
        confirmButton = {
            TextButton(enabled = password.length >= PASSWORD_MIN_LENGTH && confirm == password, onClick = { onSet(password) }) {
                Text(stringResource(R.string.sign_in_set))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

/** 「パスワードを削除」: proved by the password itself (and the code when two-factor authentication is on). */
@Composable
private fun RemovePasswordDialog(controller: AppController, totp: Boolean, onDismiss: () -> Unit, onRemoved: () -> Unit) {
    val scope = rememberCoroutineScope()
    var password by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var needsCode by remember { mutableStateOf(totp) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(R.string.sign_in_remove_password_title)) },
        text = {
            Column {
                Text(stringResource(R.string.sign_in_remove_password_body), style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(password, { password = it }, label = { Text(stringResource(R.string.common_current_password)) }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp))
                if (needsCode) {
                    OutlinedTextField(code, { code = it }, label = { Text(stringResource(R.string.login_screen_6_digit_code_or_recovery_code)) }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii),
                        modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
                }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 6.dp)) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && password.isNotEmpty() && (!needsCode || code.isNotBlank()), onClick = {
                scope.launch {
                    busy = true; error = null
                    val result = controller.removePassword(password, if (needsCode) code else null)
                    busy = false
                    result.onSuccess { onRemoved() }.onFailure { e ->
                        val api = e as? ApiException.Api
                        if (api?.code == "totp_required" || api?.code == "invalid_totp") needsCode = true
                        error = api?.let { Totp.errorText(it.code) } ?: controller.describe(e)
                    }
                }
            }) { Text(stringResource(R.string.sign_in_remove), color = MaterialTheme.colorScheme.error) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}
