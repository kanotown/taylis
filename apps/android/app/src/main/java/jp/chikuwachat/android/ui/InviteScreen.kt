package jp.chikuwachat.android.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.InvitePreviewOut
import jp.chikuwachat.android.api.ProviderMethod
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.app.SsoUse
import jp.chikuwachat.android.app.Sso
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n
import androidx.compose.ui.res.stringResource

/**
 * Joining with an invite link (M12h): paste the link, see who invites, choose a name and a password. M217 (docs/SIGN_IN.md
 * §9.2): where the server offers it, 「参加のしかた」 first — 「Google で続ける」 (a claim ticket; the form then says which
 * Google account the account will sign in with) or 「パスワードを決めて参加」. A recovery link (`kind` "recover") names the
 * account and sets its sign-in method instead (no username or display name). Apple is never offered on Android (§7).
 */
@Composable
fun InviteScreen(controller: AppController, onBack: () -> Unit) {
    var link by rememberSaveable { mutableStateOf("") }
    var target by remember { mutableStateOf<Invite.Target?>(null) }
    var preview by remember { mutableStateOf<InvitePreviewOut?>(null) }
    /** GET /auth/methods of the invite's server: the Google button's words (null: unknown, 「Google で続ける」). */
    var google by remember { mutableStateOf<ProviderMethod?>(null) }
    /** 「パスワードを決めて参加」 chosen (or the only way: a server without Google, or before M214). */
    var withPassword by rememberSaveable { mutableStateOf(false) }
    var username by rememberSaveable { mutableStateOf("") }
    var displayName by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var confirm by rememberSaveable { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val returned = controller.inviteGoogle
    val claim = returned?.claim?.takeIf { it.token == target?.token }
    val minLength = preview?.passwordMinLength ?: PASSWORD_MIN_LENGTH
    val recovery = preview?.isRecovery == true
    val hint = when {
        password.isNotEmpty() && password.length < minLength -> stringResource(R.string.common_passwords_must_be_at_least_characters, minLength)
        confirm.isNotEmpty() && confirm != password -> stringResource(R.string.common_the_passwords_dont_match)
        else -> null
    }
    val idle = !busy && !controller.busy
    val nameReady = recovery || (username.length >= 3 && displayName.isNotBlank())
    val canJoin = idle && nameReady && password.length >= minLength && confirm == password
    val canJoinWithClaim = idle && nameReady

    fun lookUp(parsed: Invite.Target) {
        scope.launch {
            busy = true; error = null
            try {
                val shown = controller.previewInvite(parsed.server, parsed.token)
                // M214: the Google button names the organisation when the server takes only its accounts.
                google = if (shown.methods.google) controller.inviteAuthMethods(parsed.server)?.google else null
                preview = shown
                target = parsed
                withPassword = !shown.methods.google
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = (e as? ApiException.Api)?.let { Invite.errorText(it.code) } ?: controller.describe(e)
            } finally { busy = false }
        }
    }

    // M217: the invite's Google sign-in came back while this screen was gone (the process died): the same link again.
    LaunchedEffect(returned?.target) {
        val back = returned?.target ?: return@LaunchedEffect
        if (target == null && back.token.isNotEmpty()) {
            link = Invite.url(back.server, back.token)
            lookUp(back)
        }
    }
    // The display name starts as the name Google gave (the person may change it).
    LaunchedEffect(claim) {
        val name = claim?.info?.name?.trim().orEmpty()
        if (claim != null && displayName.isBlank() && name.isNotEmpty()) displayName = name.take(80)
    }

    // M190: a link to a server on the internet over plain HTTP is confirmed before the server is first asked.
    val insecure = remember { InsecureServerPrompt() }
    InsecureServerDialog(insecure)
    fun check() {
        val parsed = Invite.parse(link)
        if (parsed == null) { error = L10n.str(R.string.invite_screen_the_invite_link_is_not_in); return }
        error = null
        insecure.check(parsed.server) { server ->
            // 「https で接続」: the link in the field says https too.
            if (server != parsed.server) link = link.trim().replaceFirst(Regex("^http:", RegexOption.IGNORE_CASE), "https:")
            lookUp(parsed.copy(server = server))
        }
    }

    fun continueWithGoogle() {
        val current = target ?: return
        error = null
        scope.launch {
            val url = controller.beginInviteGoogle(current.server, current.token) ?: return@launch
            if (!openSignInPage(context, url)) controller.claimNotOpened(SsoUse.INVITE, current)
        }
    }

    fun join() {
        val current = target ?: return
        scope.launch {
            busy = true; error = null
            error = if (recovery) {
                controller.recoverWithPassword(current.server, current.token, password)
            } else {
                controller.acceptInvite(current.server, current.token, username.trim(), displayName.trim(), password)
            }
            busy = false
        }
    }

    fun joinWithClaim() {
        scope.launch {
            busy = true; error = null
            error = if (recovery) controller.joinWithClaim(null, null) else controller.joinWithClaim(username.trim(), displayName.trim())
            busy = false
        }
    }

    fun forget() {
        target = null; preview = null; google = null; error = null; withPassword = false
        controller.clearInviteGoogle()
    }

    Column(
        // T1: a form of a phone's width in the middle of a tablet.
        modifier = Modifier.fillMaxSize().safeDrawingPadding().imePadding().verticalScroll(rememberScrollState()).padding(24.dp)
            .wrapContentWidth().widthIn(max = 560.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(stringResource(if (recovery) R.string.sign_in_recovery_link else R.string.invite_screen_join_with_an_invite_link), style = MaterialTheme.typography.headlineSmall)
        Spacer(Modifier.height(16.dp))
        val shown = preview
        val chosen = target
        if (chosen == null || shown == null) {
            Text(stringResource(R.string.invite_screen_paste_the_link_you_got_from), style = MaterialTheme.typography.bodyMedium)
            Spacer(Modifier.height(16.dp))
            OutlinedTextField(link, { link = it }, label = { Text(stringResource(R.string.invite_screen_invite_link)) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                placeholder = { Text("https://chat.example.com/invite/…") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done))
            Spacer(Modifier.height(16.dp))
            (error ?: returned?.error)?.let { Text(it, color = MaterialTheme.colorScheme.error); Spacer(Modifier.height(8.dp)) }
            if (busy) CircularProgressIndicator() else Button(onClick = ::check, enabled = link.isNotBlank(), modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.invite_screen_check_link)) }
            TextButton(onClick = onBack) { Text(stringResource(R.string.invite_screen_back_to_sign_in)) }
            return@Column
        }
        InviteSummary(shown, chosen)
        Spacer(Modifier.height(16.dp))
        val offersGoogle = shown.methods.google
        when {
            claim != null -> {
                // M217: the account a claim ticket proves; 「変更」 goes back to the choice (the ticket is left unused).
                if (!recovery) NameFields(username, { username = it.lowercase() }, displayName, { displayName = it })
                Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        stringResource(if (recovery) R.string.sign_in_recovering_with else R.string.sign_in_joining_as, claim.label),
                        style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = { controller.clearInviteGoogle(); error = null }, enabled = idle) { Text(stringResource(R.string.sign_in_change)) }
                }
                Spacer(Modifier.height(16.dp))
                error?.let { Text(it, color = MaterialTheme.colorScheme.error); Spacer(Modifier.height(8.dp)) }
                if (!idle) CircularProgressIndicator() else {
                    Button(onClick = ::joinWithClaim, enabled = canJoinWithClaim, modifier = Modifier.fillMaxWidth()) {
                        Text(stringResource(if (recovery) R.string.sign_in_set_up_and_sign_in else R.string.invite_screen_join))
                    }
                }
            }
            offersGoogle && !withPassword -> {
                // 「参加のしかた」: Google (its claim comes back to this screen) or a password of one's own.
                Text(
                    stringResource(if (recovery) R.string.sign_in_how_to_sign_in_from_now else R.string.sign_in_how_to_join),
                    style = MaterialTheme.typography.titleMedium, modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(12.dp))
                GoogleButton(Sso.inviteButtonText(google), enabled = idle, onClick = ::continueWithGoogle)
                Spacer(Modifier.height(8.dp))
                OutlinedButton(onClick = { withPassword = true; error = null; controller.clearInviteGoogle() }, enabled = idle, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(if (recovery) R.string.sign_in_choose_new_password else R.string.sign_in_join_with_password))
                }
                Spacer(Modifier.height(12.dp))
                (error ?: returned?.error)?.let { Text(it, color = MaterialTheme.colorScheme.error); Spacer(Modifier.height(8.dp)) }
                if (!idle) CircularProgressIndicator()
            }
            else -> {
                if (!recovery) NameFields(username, { username = it.lowercase() }, displayName, { displayName = it })
                if (!recovery) Spacer(Modifier.height(8.dp))
                OutlinedTextField(password, { password = it }, label = { Text(stringResource(R.string.invite_screen_password_at_least_characters, minLength)) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Next))
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(confirm, { confirm = it }, label = { Text(stringResource(R.string.invite_screen_password_confirm)) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done))
                Spacer(Modifier.height(16.dp))
                (hint ?: error)?.let { Text(it, color = MaterialTheme.colorScheme.error); Spacer(Modifier.height(8.dp)) }
                if (!idle) CircularProgressIndicator() else {
                    Button(onClick = ::join, enabled = canJoin, modifier = Modifier.fillMaxWidth()) {
                        Text(stringResource(if (recovery) R.string.sign_in_set_up_and_sign_in else R.string.invite_screen_join))
                    }
                    if (offersGoogle) TextButton(onClick = { withPassword = false; error = null }) { Text(stringResource(R.string.sign_in_choose_another_way)) }
                }
            }
        }
        if (idle) TextButton(onClick = ::forget) { Text(stringResource(R.string.invite_screen_use_another_link)) }
    }
}

/** Who invites and what the link gives (join), or whose sign-in method a recovery link sets; the server either way. */
@Composable
private fun InviteSummary(shown: InvitePreviewOut, chosen: Invite.Target) {
    val account = shown.account
    if (shown.isRecovery && account != null) {
        Text(stringResource(R.string.sign_in_recover_title, account.username, account.displayName), style = MaterialTheme.typography.titleMedium)
    } else {
        Text(stringResource(R.string.invite_screen_invited_you, shown.invitedBy), style = MaterialTheme.typography.titleMedium)
        if (shown.role == "admin") Text(stringResource(R.string.invite_screen_you_will_join_as_an_administrator), style = MaterialTheme.typography.bodySmall)
        // M142 (docs/ROLES.md §8): 「運営」; otherwise a manager is a member on the phones.
        if (shown.role == "manager") Text(stringResource(R.string.invite_screen_you_will_join_as_a_manager), style = MaterialTheme.typography.bodySmall)
        shown.lab?.let { Text(Invite.labText(it), style = MaterialTheme.typography.bodySmall) }
        if (shown.channels.isNotEmpty()) Text(stringResource(R.string.invite_screen_channels_youll_join) + shown.channels.joinToString(" ") { "#$it" }, style = MaterialTheme.typography.bodySmall)
    }
    Text(stringResource(R.string.invite_screen_server, chosen.server), style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun NameFields(username: String, onUsername: (String) -> Unit, displayName: String, onDisplayName: (String) -> Unit) {
    OutlinedTextField(username, onUsername, label = { Text(stringResource(R.string.common_username_3_32_characters_a_z)) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next))
    Spacer(Modifier.height(8.dp))
    OutlinedTextField(displayName, onDisplayName, label = { Text(stringResource(R.string.common_display_name)) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next))
}
