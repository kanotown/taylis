package jp.chikuwachat.android.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.KeyboardArrowDown
import androidx.compose.material.icons.outlined.KeyboardArrowUp
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import java.util.IdentityHashMap

/*
 * M225 (docs/WIKI.md §34.3-7, the desktop's §29.3 ⌘F): 「ページ内を検索」 in a page's reader. The words are looked for in
 * the text as it shows (a link's title, a mention's name), case ignored, in each paragraph line, heading, list item,
 * checklist item, table cell and toggle title on its own (never across them); a closed toggle's content too — the
 * current match's toggles are opened. Every match is marked, the current one more strongly, and the list scrolls to its
 * block. 「n / m」, ∧ ∨ (and the keyboard's search key) go to the previous / next one, around the ends. The marks are
 * spans over the drawn text: the body is not changed.
 */

/** One piece of text the reader draws with [BodyInline.build]: its tokens (the very list drawn), its top block, its toggles. */
class FindUnit(val tokens: List<BodyToken>, val topIndex: Int, val toggles: List<Int>)

/** Where a match is: its unit and which of that unit's matches. */
data class FindPlace(val unit: Int, val ordinal: Int)

object PageFind {
    /** Where `query` is in `text`, case ignored, not overlapping; none for a blank query. */
    fun matches(text: String, query: String): List<IntRange> {
        if (query.isBlank() || query.length > text.length) return emptyList()
        val out = ArrayList<IntRange>()
        var at = 0
        while (at <= text.length - query.length) {
            if (text.regionMatches(at, query, 0, query.length, ignoreCase = true)) {
                out.add(at until at + query.length)
                at += query.length
            } else at += 1
        }
        return out
    }

    /** The pieces of text of a page's blocks in the order the reader draws them (code, images and embeds are not text). */
    fun units(blocks: List<BodyBlock>): List<FindUnit> {
        val out = ArrayList<FindUnit>()
        fun walk(block: BodyBlock, top: Int, toggles: List<Int>) {
            when (block) {
                is BodyBlock.Heading -> out.add(FindUnit(block.tokens, top, toggles))
                is BodyBlock.Paragraph -> block.lines.forEach { out.add(FindUnit(it, top, toggles)) }
                is BodyBlock.Quote -> block.blocks.forEach { walk(it, top, toggles) }
                is BodyBlock.ListBlock -> block.items.forEach { out.add(FindUnit(it.tokens, top, toggles)) }
                is BodyBlock.Tasks -> block.items.forEach { out.add(FindUnit(it.tokens, top, toggles)) }
                is BodyBlock.Table -> {
                    block.header.forEach { out.add(FindUnit(it, top, toggles)) }
                    block.rows.forEach { row -> row.forEach { out.add(FindUnit(it, top, toggles)) } }
                }
                is BodyBlock.Callout -> block.blocks.forEach { walk(it, top, toggles) }
                is BodyBlock.Toggle -> {
                    if (block.title.isNotEmpty()) out.add(FindUnit(block.title, top, toggles))
                    block.blocks.forEach { walk(it, top, toggles + block.line) }
                }
                else -> Unit
            }
        }
        blocks.forEachIndexed { index, block -> walk(block, index, emptyList()) }
        return out
    }

    /** The `n`th match (0-based) of the page, from each unit's count; null when there is no such match. */
    fun locate(counts: List<Int>, n: Int): FindPlace? {
        if (n < 0) return null
        var left = n
        counts.forEachIndexed { unit, count ->
            if (left < count) return FindPlace(unit, left)
            left -= count
        }
        return null
    }

    /** The next (`step` 1) or previous (−1) match, around the ends; 0 when there are none. */
    fun step(current: Int, total: Int, step: Int): Int = if (total <= 0) 0 else Math.floorMod(current + step, total)

    /** After the page changed: the same place when it is still there, else the last one (0 when none). */
    fun keep(current: Int, total: Int): Int = if (total <= 0) 0 else current.coerceAtMost(total - 1)

    /** The first match number of each unit (the sum of the counts before it). */
    fun starts(counts: List<Int>): IntArray {
        val out = IntArray(counts.size)
        var sum = 0
        counts.forEachIndexed { i, c ->
            out[i] = sum
            sum += c
        }
        return out
    }

    /** `text` with its matches marked; the one numbered `current` (counting from `first`) marked more strongly. */
    fun mark(text: AnnotatedString, query: String, first: Int?, current: Int, all: SpanStyle, now: SpanStyle): AnnotatedString {
        val found = matches(text.text, query)
        if (found.isEmpty()) return text
        return buildAnnotatedString {
            append(text)
            found.forEachIndexed { i, range ->
                addStyle(if (first != null && first + i == current) now else all, range.first, range.last + 1)
            }
        }
    }
}

/** The find bar's state, held by the page's screen: open or not, the words, the current match, how many there are. */
class PageFindState {
    var open by mutableStateOf(false)
    var query by mutableStateOf("")
    var current by mutableIntStateOf(0)
    var total by mutableIntStateOf(0)
    /** Moves with every ∧ / ∨ (and a new query): the reader scrolls to the current match then. */
    var jumps by mutableIntStateOf(0)

    fun close() {
        open = false
        query = ""
        current = 0
        total = 0
    }

    fun move(step: Int) {
        current = PageFind.step(current, total, step)
        jumps++
    }
}

/**
 * The reader's inline drawing with the find marks: each drawn piece looks up its first match number by the identity of
 * its tokens ([PageFind.units]); one drawn from other tokens is marked without a current match.
 */
fun findInline(inline: BodyInline, units: List<FindUnit>, counts: List<Int>, query: String, current: Int, all: SpanStyle, now: SpanStyle): BodyInline {
    if (query.isBlank()) return inline
    val starts = PageFind.starts(counts)
    val first = IdentityHashMap<List<BodyToken>, Int>()
    units.forEachIndexed { i, unit -> if (!first.containsKey(unit.tokens)) first[unit.tokens] = starts[i] }
    return BodyInline({ tokens -> PageFind.mark(inline.build(tokens), query, first[tokens], current, all, now) }, inline.inlineContent)
}

/** The marks' colours: every match the search hits' yellow, the current one orange (both themes). */
@Composable
fun findStyles(): Pair<SpanStyle, SpanStyle> {
    val dark = MaterialTheme.colorScheme.surface.luminance() < 0.5f
    val all = SpanStyle(background = if (dark) Color(0xFF6B5A1A) else Color(0xFFFFE58A))
    val now = SpanStyle(background = if (dark) Color(0xFFB45309) else Color(0xFFFFA94D))
    return all to now
}

/** The bar under the page's bar: the field, 「n / m」 (「0 件」 in red), ∧ ∨ and ×. */
@Composable
fun PageFindBar(state: PageFindState) {
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    Row(Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlinedTextField(
            state.query,
            { text ->
                state.query = text.take(200)
                state.current = 0
                state.jumps++
            },
            singleLine = true,
            leadingIcon = { Icon(Icons.Outlined.Search, contentDescription = null) },
            placeholder = { Text(stringResource(R.string.docs_find_in_page)) },
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { state.move(1) }),
            modifier = Modifier.weight(1f).focusRequester(focus),
        )
        val count = when {
            state.query.isBlank() -> ""
            state.total == 0 -> stringResource(R.string.docs_find_none)
            else -> stringResource(R.string.docs_find_count, state.current + 1, state.total)
        }
        Text(
            count, style = MaterialTheme.typography.labelMedium,
            color = if (state.query.isNotBlank() && state.total == 0) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(horizontal = 8.dp).semantics { liveRegion = LiveRegionMode.Polite },
        )
        IconButton(onClick = { state.move(-1) }, enabled = state.total > 0) {
            Icon(Icons.Outlined.KeyboardArrowUp, contentDescription = L10n.str(R.string.docs_find_prev))
        }
        IconButton(onClick = { state.move(1) }, enabled = state.total > 0) {
            Icon(Icons.Outlined.KeyboardArrowDown, contentDescription = L10n.str(R.string.docs_find_next))
        }
        IconButton(onClick = { state.close() }) { Icon(Icons.Outlined.Close, contentDescription = L10n.str(R.string.docs_find_close)) }
    }
}
