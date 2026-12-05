package jp.chikuwachat.android

import jp.chikuwachat.android.api.MessageOut
import jp.chikuwachat.android.sync.MessageState
import jp.chikuwachat.android.ui.DocPageText
import jp.chikuwachat.android.ui.ListPlace
import jp.chikuwachat.android.ui.ListPlaces
import jp.chikuwachat.android.ui.ThreadRows
import jp.chikuwachat.android.ui.parseBlockSpans
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * M238 (Android, docs/MOBILE_UI.md §33.9): a list's place by its items' keys (a timeline, a thread, a Docs page coming
 * back), the threads' places for opening them again, and the Docs reader's block keys.
 */
class ListPlaceTest {
    private fun reply(id: String, seq: Int) = MessageState.from(
        MessageOut(id = id, channelId = "c1", senderId = "bob", seq = seq, updatedSeq = seq, parentId = "p", body = id, createdAt = "2026-12-05T01:00:00Z", deleted = false),
    )

    // --- jump 2: rows that came in meanwhile ---

    @Test
    fun `a reversed timeline given back after new rows puts the row it was left at back in place`() {
        // Newest first (index 0 at the bottom). Left reading m40 at index 3; three rows came in below it meanwhile.
        val before = listOf("m43", "m42", "m41", "m40", "m39")
        val place = ListPlaces.of(before, index = 3, offset = 12)!!
        assertEquals(ListPlace("m40", 12), place)
        val after = listOf("m46", "m45", "m44") + before
        // Its saved index (3) now shows m43: the list goes to m40's index instead.
        assertEquals(6, ListPlaces.restoreIndex(place, after, savedIndex = 3))
    }

    @Test
    fun `nothing moves when the row is where it was, is gone, or no place was kept`() {
        val keys = listOf("a", "b", "c")
        assertNull(ListPlaces.restoreIndex(ListPlace("b", 0), keys, savedIndex = 1))
        assertNull(ListPlaces.restoreIndex(ListPlace("gone", 0), keys, savedIndex = 1)) // trimmed or deleted: the saved index stays
        assertNull(ListPlaces.restoreIndex(null, keys, savedIndex = 1))
        assertNull(ListPlaces.of(emptyList(), 0, 0))
    }

    @Test
    fun `a place survives saving`() {
        for (place in listOf(ListPlace("m1", 0), ListPlace("b:12:-345#2", -40, atEnd = true), ListPlace("odd\nkey", 7))) {
            assertEquals(place, ListPlaces.decode(ListPlaces.encode(place)))
        }
        assertNull(ListPlaces.decode(ListPlaces.encode(null)))
        assertNull(ListPlaces.decode("garbage"))
    }

    // --- threads opened again (desktop parity) ---

    @Test
    fun `a thread opened again starts where it was left, unless it was at its newest reply or a message is shown`() {
        val replies = (1..5).map { reply("r$it", it) }
        val keys = ThreadRows.keys(hasParent = true, replies)
        assertEquals(listOf(ThreadRows.PARENT_KEY, ThreadRows.DIVIDER_KEY) + replies.map { it.rowKey }, keys)
        val memory = ListPlaces.Memory()
        memory.save("p", ListPlace(replies[1].rowKey, 30))
        val place = memory.reopen("p")!!
        assertEquals(3, ThreadRows.reopenIndex(keys, place, focusId = null))
        assertNull(ThreadRows.reopenIndex(keys, place, focusId = "r4")) // a link, a search hit, a notification wins
        assertNull(ThreadRows.reopenIndex(keys.take(2), place, focusId = null)) // that reply is not here (yet)
        memory.save("p", ListPlace(replies.last().rowKey, 0, atEnd = true))
        assertNull(memory.reopen("p")) // left at the newest reply: it lands as before (the first new reply, the newest)
        memory.save("p", null)
        assertEquals(0, memory.size)
    }

    @Test
    fun `a thread back on screen is not scrolled to its notification's reply again`() {
        // Opened at a reply (centred), read on, a page opened from it and back (or a rotation): the same request.
        assertEquals(false, ThreadRows.scrollsToFocus("r3:7", positioned = true, centeredFor = "r3:7"))
        // A link in the thread tapped (again): a new request.
        assertEquals(true, ThreadRows.scrollsToFocus("r3:8", positioned = true, centeredFor = "r3:7"))
        assertEquals(false, ThreadRows.scrollsToFocus("r3:8", positioned = false, centeredFor = null)) // the placement does it
        assertEquals(false, ThreadRows.scrollsToFocus(null, positioned = true, centeredFor = "r3:7"))
    }

    @Test
    fun `the threads' places are kept for the most recent ones only`() {
        val memory = ListPlaces.Memory(cap = 3)
        for (i in 1..3) memory.save("t$i", ListPlace("k$i", i))
        memory.reopen("t1") // used: the most recent now
        memory.save("t4", ListPlace("k4", 4))
        assertEquals(3, memory.size)
        assertNull(memory.reopen("t2"))
        assertEquals(ListPlace("k1", 1), memory.reopen("t1"))
    }

    // --- Docs: the reader keyed by its blocks ---

    @Test
    fun `a block keeps its key when others are written above it`() {
        val text = "# One\nalpha\n# Two\nbeta\n- a\n- b"
        val keys = DocPageText.blockKeys(text, parseBlockSpans(text, canvas = true))
        assertEquals(5, keys.size)
        val edited = "# Zero\nnew lines\nabove\n$text"
        val after = DocPageText.blockKeys(edited, parseBlockSpans(edited, canvas = true))
        assertEquals(7, after.size)
        assertEquals(keys, after.drop(2)) // the blocks below the new ones keep theirs (by index, each moved by two)
    }

    @Test
    fun `blocks with the same lines get keys of their own, and an edited block a new one`() {
        val text = "# A\nsame\n# B\nsame\n# C\nother"
        val keys = DocPageText.blockKeys(text, parseBlockSpans(text, canvas = true))
        assertEquals(6, keys.toSet().size)
        val edited = "# A\nsame\n# B\nsame!\n# C\nother"
        val after = DocPageText.blockKeys(edited, parseBlockSpans(edited, canvas = true))
        assertEquals(keys.take(3), after.take(3))
        assertNotEquals(keys[3], after[3])
        assertEquals(keys.drop(4), after.drop(4))
        assertEquals(
            listOf(DocPageText.TITLE_KEY) + keys + DocPageText.BACKLINKS_KEY,
            DocPageText.readerKeys(keys, children = false, backlinks = true),
        )
    }
}
