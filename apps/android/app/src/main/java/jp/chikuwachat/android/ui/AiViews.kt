package jp.chikuwachat.android.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.AiAgentPublic
import jp.chikuwachat.android.api.AiAskTargetOut
import jp.chikuwachat.android.api.AiDocSourceOut
import jp.chikuwachat.android.api.AiRunOut
import jp.chikuwachat.android.api.AiSourceOut
import jp.chikuwachat.android.api.AiSummaryTargetOut
import jp.chikuwachat.android.api.ErrorTexts
import jp.chikuwachat.android.sync.AiAskState
import jp.chikuwachat.android.sync.AiHub
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.AiSummaryPhase
import jp.chikuwachat.android.sync.AiSummaryRequest
import jp.chikuwachat.android.sync.AiSummaryState
import kotlinx.coroutines.launch
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n
import androidx.compose.ui.res.stringResource

/** M66 (docs/AI.md §4, §6): the words of the AI screens, kept apart from the views for the unit tests. */
object AiTexts {
    /** The three choices of a conversation's 「要約」, in order. */
    fun choices(channelId: String): List<Pair<String, AiSummaryRequest>> = listOf(
        L10n.str(R.string.ai_views_summarize_unread) to AiSummaryRequest(channelId, "unread"),
        L10n.str(R.string.ai_views_summarize_the_last_day) to AiSummaryRequest(channelId, "recent", days = 1),
        L10n.str(R.string.ai_views_summarize_the_last_7_days) to AiSummaryRequest(channelId, "recent", days = 7),
    )

    fun threadRequest(channelId: String, parentId: String) = AiSummaryRequest(channelId, "thread", threadId = parentId)

    fun title(request: AiSummaryRequest): String = when (request.scope) {
        "unread" -> L10n.str(R.string.ai_views_summary_of_unread)
        "thread" -> L10n.str(R.string.ai_views_thread_summary)
        "recent" -> L10n.str(R.string.ai_views_summary_of_the_last_days, request.days ?: 1)
        else -> L10n.str(R.string.common_summary)
    }

    /** While the sheet waits: asked, queued at the server, or being written. */
    fun progress(state: AiSummaryState): String? = when (state.phase) {
        AiSummaryPhase.REQUESTING -> L10n.str(R.string.ai_views_requesting)
        AiSummaryPhase.RUNNING -> if (state.run?.status == "running") L10n.str(R.string.ai_views_writing_the_summary) else L10n.str(R.string.ai_views_waiting_in_line)
        else -> null
    }

    /** §2.3: the oldest messages beyond what fits were left out. */
    fun omittedNote(count: Int): String? = if (count > 0) L10n.str(R.string.ai_views_left_out_older_messages, count) else null

    /** §4: shown on a channel's details while an AI bot is a member; null otherwise. */
    fun memberNotice(agents: List<AiAgentPublic>, memberIds: Collection<String>): String? {
        val present = agents.filter { it.botUserId in memberIds }
        val names = present.map { it.name }.distinct()
        if (names.isEmpty()) return null
        // §12: each bot's model decides where its part goes (Anthropic, OpenAI or both), as on the web.
        fun where(bots: List<AiAgentPublic>) = listOfNotNull(
            "Anthropic".takeIf { bots.any { !it.model.startsWith("gpt-") } },
            "OpenAI".takeIf { bots.any { it.model.startsWith("gpt-") } },
        ).joinToString(L10n.str(R.string.ai_views_and))
        val separator = L10n.str(R.string.common_list_separator)
        val text = L10n.str(R.string.ai_views_ai_present, names.joinToString(separator), where(present))
        // §14: a bot with web search also sends queries made from the conversation to the web, through its provider.
        val searchers = present.filter { it.webSearch }
        if (searchers.isEmpty()) return text
        return text + L10n.str(R.string.ai_views_ai_web_search, searchers.map { it.name }.distinct().joinToString(separator), where(searchers))
    }

    val PRIVATE_NOTE: String get() = L10n.str(R.string.ai_views_only_you_can_see_this_summary)

    private fun providerLabel(provider: String): String = when (provider) {
        "openai" -> "OpenAI"
        "anthropic" -> "Anthropic"
        else -> provider
    }

    /**
     * Review v0.1.18 #2: the line under the 「要約」 choices — 「要約は <bot> (<provider>) に送られます」, or the reason a
     * summary cannot be asked for now (the shared error texts). Null: nothing to say (no target, an older server).
     */
    fun targetLine(target: AiSummaryTargetOut?): String? {
        target ?: return null
        if (!target.available) return target.reason?.let { ErrorTexts.code(it) } ?: L10n.str(R.string.ai_views_cant_summarize_right_now)
        val provider = target.provider?.takeIf { it.isNotBlank() } ?: return null
        val name = target.agentName?.takeIf { it.isNotBlank() }
        return if (name != null) L10n.str(R.string.ai_views_the_summary_is_sent_to, name, providerLabel(provider)) else L10n.str(R.string.ai_views_the_summary_is_sent_to_2, providerLabel(provider))
    }

    /** The choices are disabled while the server says no; an unknown target (an older server) leaves them as before. */
    fun choicesDisabled(target: AiSummaryTargetOut?): Boolean = target?.available == false

    /** The summary sheet's caption: the provider and model the run actually used, e.g. 「OpenAI · gpt-6.1-sol」. */
    fun runCaption(run: AiRunOut?): String? {
        run ?: return null
        val model = run.model?.takeIf { it.isNotBlank() }
        val provider = run.provider?.takeIf { it.isNotBlank() } ?: model?.let { if (it.startsWith("gpt-")) "openai" else "anthropic" } ?: return null
        return if (model != null) "${providerLabel(provider)} · $model" else providerLabel(provider)
    }

    // --- 「AI に聞く」 (M71, docs/AI.md §13) ----------------------------------------------------------------------

    val ASK_NOTE: String get() = L10n.str(R.string.ai_views_only_you_can_see_this_answer)

    /** The line beside 「AI に聞く」: where the question goes, or why it cannot be asked (null: nothing to say). */
    fun askTargetLine(target: AiAskTargetOut?): String? {
        target ?: return null
        if (!target.available) return when (val reason = target.reason.orEmpty()) {
            "ai_private_not_allowed" -> L10n.str(R.string.ai_views_this_conversations_bot_cant_read_private)
            "ai_budget_exceeded" -> L10n.str(R.string.ai_views_this_months_ai_usage_limit_has)
            else -> ErrorTexts.code(reason) ?: AiHub.texts[reason] ?: L10n.str(R.string.ai_views_cant_ask_ai_right_now)
        }
        val provider = target.provider?.takeIf { it.isNotBlank() } ?: return null
        val name = target.agentName?.takeIf { it.isNotBlank() }
        val where = if (name != null) "$name (${providerLabel(provider)})" else providerLabel(provider)
        return L10n.str(R.string.ai_views_your_question_and_the_messages_found, where) // AI.md §13.6, the same words on the three clients
    }

    /** Too long for the server (1〜200 字, counted in characters): not asked (the entry stays hidden, as on the web). */
    fun askTooLong(question: String): Boolean = question.codePointCount(0, question.length) > Search.ASK_MAX

    /** While the question waits: the server searches (asked, queued), then the model writes. */
    fun askProgress(state: AiAskState): String? = when (state.phase) {
        AiSummaryPhase.REQUESTING -> L10n.str(R.string.ai_views_searching_messages)
        AiSummaryPhase.RUNNING -> if (state.run?.status == "running") L10n.str(R.string.ai_views_writing_the_answer) else L10n.str(R.string.ai_views_searching_messages)
        else -> null
    }

    /**
     * §13.2 5: what was left out for a bot without allow_private — since M202 (§17.2) private conversations' hits and
     * private pages and files together, so the note counts 「件」 without saying which.
     */
    fun askOmittedNote(count: Int): String? = if (count > 0) L10n.plural(R.plurals.ai_views_left_out_private_items, count, count) else null

    /** An answer's citations: [3], [1][4], [1, 4], [1、4] (not a Markdown link's label already). */
    // i18n: keep (citation pattern)
    private val CITATION = Regex("""\[(\d+(?:\s*[,、]\s*\d+)*)](?!\()""")
    // i18n: keep (citation separators)
    private val CITATION_SPLIT = Regex("""\s*[,、]\s*""")

    /**
     * §13.3: the answer's citations as message links on this server (`<base>/m/<id>`, which the message body opens in
     * place), one link per number; drawn as 「[n]」 (MessageBody's `citations`). M203 (§17.3): a cited page or file links
     * to it ([docLink]; the sheet opens those through MessageBody's `citationLinks`). A group with a number that is not
     * among the sources stays as it was.
     */
    fun linkCitations(output: String, sources: List<AiSourceOut>, baseUrl: String, docSources: List<AiDocSourceOut> = emptyList()): String {
        val base = baseUrl.trimEnd('/')
        val links = HashMap<Int, String>()
        sources.filter { it.messageId.isNotBlank() }.forEach { links[it.n] = "$base/m/${it.messageId}" }
        docSources.forEach { doc -> docLink(base, doc)?.let { links[doc.n] = it } }
        if (links.isEmpty()) return output
        return CITATION.replace(output) { match ->
            val numbers = match.groupValues[1].split(CITATION_SPLIT).map { it.toIntOrNull() }
            if (numbers.any { it == null || it !in links }) match.value
            else numbers.joinToString(" ") { n -> "[$n](${links.getValue(n!!)})" }
        }
    }

    // --- pages and files among the sources (M203, docs/AI.md §17) ------------------------------------------------

    /**
     * Where a cited page or file opens, as this server's own links (the desktop's docSourceLink): a page
     * `<base>/p/<id>`, a file `<base>/d/<id>`; null for one without its id or of a kind this app does not know.
     */
    fun docLink(baseUrl: String, doc: AiDocSourceOut): String? {
        if (!doc.openable) return null
        val base = baseUrl.trimEnd('/')
        return if (doc.isPage) "$base/p/${doc.pageId}" else "$base/d/${doc.fileId}"
    }

    /**
     * The place of a cited page or file in the UI's language: the server writes it in Japanese (「ドキュメント / 手引き」,
     * 「ドライブ / 研究室ドライブ / 2025 年度」); its first parts are named here, the rest are titles and folder names.
     */
    fun docPath(doc: AiDocSourceOut): String {
        val parts = doc.path.split(" / ").toMutableList()
        if (doc.isPage && parts[0] == SERVER_DOCS) parts[0] = L10n.str(R.string.docs_title)
        if (doc.isFile && parts[0] == SERVER_DRIVE) {
            parts[0] = L10n.str(R.string.drive_title)
            when (parts.getOrNull(1)) {
                SERVER_WORKSPACE_DRIVE -> parts[1] = L10n.str(R.string.drive_location_workspace)
                SERVER_MY_DRIVE -> parts[1] = L10n.str(R.string.drive_location_mine)
            }
        }
        return parts.joinToString(" / ")
    }

    /** A cited page's or file's 「9月26日 (金) 更新」 (the timeline's day words); null when the time cannot be read. */
    fun docUpdated(iso: String, now: java.time.ZonedDateTime = java.time.ZonedDateTime.now()): String? {
        val at = Timeline.parse(iso, now.zone) ?: return null
        return L10n.str(R.string.ask_views_updated, Timeline.dateLabel(at.toLocalDate(), now.toLocalDate()))
    }

    // i18n: keep (the server's Japanese names in AiDocSourceOut.path)
    private const val SERVER_DOCS = "ドキュメント"
    // i18n: keep
    private const val SERVER_DRIVE = "ドライブ"
    // i18n: keep
    private const val SERVER_WORKSPACE_DRIVE = "研究室ドライブ"
    // i18n: keep
    private const val SERVER_MY_DRIVE = "マイドライブ"

    /** A past question that has no answer to show (yet): said beside its date in the history. */
    fun historyStatus(run: AiRunOut): String? = when (run.status) {
        "done" -> null
        "failed" -> L10n.str(R.string.ai_views_failed)
        else -> L10n.str(R.string.ai_views_in_progress)
    }

    /** A cited message's line: 「送り手 · 会話 · スレッド · 日時」. */
    fun sourceLine(sender: String, conversation: String, reply: Boolean, time: String): String =
        listOfNotNull(sender, conversation, L10n.str(R.string.common_thread).takeIf { reply }, time.takeIf { it.isNotBlank() }).joinToString(" · ")
}

/** 「AI」 beside an AI bot's name (instead of 「BOT」) and on its mention candidate. */
@Composable
fun AiBadge(modifier: Modifier = Modifier) {
    Surface(shape = MaterialTheme.shapes.extraSmall, color = MaterialTheme.colorScheme.tertiaryContainer, modifier = modifier) {
        Text("AI", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onTertiaryContainer, modifier = Modifier.padding(horizontal = 4.dp, vertical = 1.dp))
    }
}

/** §4: the notice on a channel's details while an AI bot is a member. */
@Composable
fun AiMemberNotice(text: String, modifier: Modifier = Modifier) {
    Surface(shape = MaterialTheme.shapes.small, color = MaterialTheme.colorScheme.surfaceVariant, modifier = modifier.fillMaxWidth()) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.Top) {
            Icon(Icons.Default.AutoAwesome, contentDescription = null, modifier = Modifier.size(18.dp).padding(top = 2.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = 8.dp))
        }
    }
}

/**
 * The AI sheets of the main screen: the 「要約」 choices for [AppController.aiSummaryChooser], and the summary itself
 * ([AppController.aiSummary]: progress, then the Markdown through the message body's renderer, or the failure).
 */
@Composable
fun AiSheets(controller: AppController) {
    controller.aiSummaryChooser?.let { channelId -> AiSummaryChooser(controller, channelId) }
    controller.aiSummary?.let { AiSummarySheet(controller, it) }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AiSummaryChooser(controller: AppController, channelId: String) {
    val sheet = rememberModalBottomSheetState()
    // Review v0.1.18 #2: where the summary would go, read as the choices open.
    LaunchedEffect(channelId) { controller.loadSummaryTarget(channelId) }
    val target = controller.aiSummaryTargets[channelId]
    val disabled = AiTexts.choicesDisabled(target)
    ModalBottomSheet(onDismissRequest = { controller.aiSummaryChooser = null }, sheetState = sheet) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 16.dp)) {
            Text(stringResource(R.string.common_summary), style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(horizontal = 24.dp, vertical = 8.dp))
            AiTexts.choices(channelId).forEach { (label, request) ->
                Text(
                    label,
                    style = MaterialTheme.typography.bodyLarge,
                    color = if (disabled) MaterialTheme.colorScheme.onSurface.copy(alpha = 0.38f) else MaterialTheme.colorScheme.onSurface,
                    modifier = Modifier.fillMaxWidth().heightIn(min = TouchTarget.MIN).clickable(enabled = !disabled) { controller.requestSummary(request) }.padding(horizontal = 24.dp, vertical = 14.dp),
                )
            }
            AiSummaryTargetLine(target, Modifier.padding(horizontal = 24.dp, vertical = 4.dp))
            Text(AiTexts.PRIVATE_NOTE, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 24.dp, vertical = 8.dp))
        }
    }
}

/** Review v0.1.18 #2: the line under the 「要約」 choices (AiTexts.targetLine); nothing without a target. */
@Composable
fun AiSummaryTargetLine(target: AiSummaryTargetOut?, modifier: Modifier = Modifier) {
    val line = AiTexts.targetLine(target) ?: return
    Text(
        line, style = MaterialTheme.typography.bodySmall, modifier = modifier,
        color = if (target?.available == false) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AiSummarySheet(controller: AppController, state: AiSummaryState) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    // sheet.hide() animates: the composition's scope (it has the frame clock), not controller.scope (see AskViews).
    val scope = rememberCoroutineScope()
    val store = controller.store
    val version by store.version.collectAsState()
    val channelName = store.channel(state.request.channelId)?.let { channelTitle(it, store) }
    fun close() {
        scope.launch { sheet.hide() }.invokeOnCompletion { controller.closeSummary() }
    }
    ModalBottomSheet(onDismissRequest = { controller.closeSummary() }, sheetState = sheet) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 20.dp).padding(bottom = 16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Default.AutoAwesome, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
                Column(Modifier.weight(1f).padding(start = 8.dp)) {
                    Text(AiTexts.title(state.request), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    if (channelName != null) Text(channelName, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(vertical = 12.dp)) {
                val progress = AiTexts.progress(state)
                val failure = state.failureText
                val output = state.run?.output
                when {
                    progress != null -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(vertical = 16.dp)) {
                        CircularProgressIndicator(modifier = Modifier.size(24.dp), strokeWidth = 2.dp)
                        Text(progress, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    failure != null -> Text(failure, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(vertical = 8.dp))
                    else -> {
                        AiTexts.omittedNote(state.run?.omittedCount ?: 0)?.let {
                            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = 8.dp))
                        }
                        SelectionContainer {
                            MessageBody(
                                output?.takeIf { it.isNotBlank() } ?: stringResource(R.string.ai_views_nothing_to_summarize), store.users, groups = store.groups,
                                internalBase = controller.serverBase,
                                onOpenMessage = { id -> close(); controller.scope.launch { controller.openPermalink(id) } },
                                customEmoji = store.customEmoji, emojiImages = store.emojiImages, emojiAnimations = store.emojiAnimations,
                                onNeedEmojiImage = { controller.loadEmojiImage(it) }, version = version,
                            )
                        }
                    }
                }
            }
            Text(AiTexts.PRIVATE_NOTE, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            AiTexts.runCaption(state.run)?.let {
                Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 2.dp))
            }
            Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.End) {
                if (state.phase == AiSummaryPhase.FAILED) TextButton(onClick = { controller.retrySummary() }) { Text(stringResource(R.string.common_try_again)) }
                TextButton(onClick = ::close) { Text(stringResource(R.string.common_close)) }
            }
        }
    }
}
