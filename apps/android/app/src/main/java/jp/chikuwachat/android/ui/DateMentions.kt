package jp.chikuwachat.android.ui

import java.time.DateTimeException
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.temporal.ChronoUnit

/**
 * M233 (docs/WIKI.md §34.24, apps/shared/inline-format.json `date_mention`): a date mention of the canvas dialect,
 * `<@date:2026-12-04>` or with a time `<@date:2026-12-04T15:00+09:00>` (24-hour hours and minutes and the offset it was
 * written in). The tokenizer ([tokenizeDocInline]) reads the shape; this checks the value (a real calendar date in the
 * years 0001–9999, hour 00–23, minute 00–59, offset hours 00–14 and minutes 00–59) and says what the chip shows
 * ([label]), what TalkBack reads ([spoken]) and what plain text has ([reading]). Pure: the JVM tests run the shared cases.
 *
 * The chip's words are fixed tables for the three languages (never the platform's locale patterns), so they are the
 * shared `labels` cases exactly on every Android version; any other language reads as Japanese.
 */
object DateMentions {
    /** A checked value: the day as written, and the time and its offset (both null for a date alone). */
    data class Value(val date: LocalDate, val time: LocalTime?, val offset: ZoneOffset?)

    // [0-9], not \d: Android's ICU regex takes any Unicode digit for \d (full-width ２０２６ too).
    private val VALUE = Regex("""^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:T([0-9]{2}):([0-9]{2})([+-])([0-9]{2}):([0-9]{2}))?$""")

    /** The value of a token as written, when it is a real date (and time); null keeps the whole token text. */
    fun parse(value: String): Value? {
        val m = VALUE.matchEntire(value) ?: return null
        val g = m.groupValues
        val year = g[1].toInt()
        if (year < 1) return null
        val date = try {
            LocalDate.of(year, g[2].toInt(), g[3].toInt())
        } catch (_: DateTimeException) {
            return null
        }
        if (g[4].isEmpty()) return Value(date, null, null)
        val hour = g[4].toInt()
        val minute = g[5].toInt()
        val offsetHours = g[7].toInt()
        val offsetMinutes = g[8].toInt()
        if (hour > 23 || minute > 59 || offsetHours > 14 || offsetMinutes > 59) return null
        val sign = if (g[6] == "-") -1 else 1
        return Value(date, LocalTime.of(hour, minute), ZoneOffset.ofHoursMinutes(sign * offsetHours, sign * offsetMinutes))
    }

    /**
     * What a reader's plain text has (the shared `reading`): `2026-12-04`, with a time `2026-12-04 15:00` on the clock it
     * was written in (the offset left out). A value that is not a date stays as it is.
     */
    fun reading(value: String): String {
        if (parse(value) == null) return value
        return if (value.length > 10) value.substring(0, 10) + " " + value.substring(11, 16) else value
    }

    /**
     * What the chip says for a reader at [now] in [zone] with the UI language [locale] (the shared `labels`): yesterday /
     * today / tomorrow by the reader's calendar day, else the month, day and weekday, with the year when it is not the
     * reader's current year. A date alone is never moved between zones; a time is the instant shown in the reader's zone
     * (its day too), `H:mm` after the day: a space after a relative word and in English, none after the full-width `）`.
     */
    fun label(value: String, now: Instant, zone: ZoneId, locale: String): String {
        val parsed = parse(value) ?: return value
        val words = Words.of(locale)
        val (day, clock) = shown(parsed, zone)
        val today = now.atZone(zone).toLocalDate()
        val relative = when (ChronoUnit.DAYS.between(today, day)) {
            -1L -> words.yesterday
            0L -> words.today
            1L -> words.tomorrow
            else -> null
        }
        if (relative != null) return if (clock == null) relative else "$relative $clock"
        return absolute(day, clock, words, withYear = day.year != today.year)
    }

    /**
     * What TalkBack reads for the chip: the full date, always with its year (and the time in the reader's zone), never a
     * relative word — 「2026年12月4日（金）15:00」, "Fri, Dec 4, 2026 15:00", 「2026年12月4日（周五）15:00」.
     */
    fun spoken(value: String, zone: ZoneId, locale: String): String {
        val parsed = parse(value) ?: return value
        val (day, clock) = shown(parsed, zone)
        return absolute(day, clock, Words.of(locale), withYear = true)
    }

    /** The day and the `H:mm` the reader sees: a date alone as written; a time as its instant in [zone]. */
    private fun shown(value: Value, zone: ZoneId): Pair<LocalDate, String?> {
        val time = value.time ?: return value.date to null
        val local = OffsetDateTime.of(value.date, time, value.offset).toInstant().atZone(zone)
        return local.toLocalDate() to "${local.hour}:" + local.minute.toString().padStart(2, '0')
    }

    private fun absolute(day: LocalDate, clock: String?, words: Words, withYear: Boolean): String {
        val weekday = words.weekdays[day.dayOfWeek.value - 1]
        return if (words == Words.EN) {
            "$weekday, ${words.months[day.monthValue - 1]} ${day.dayOfMonth}" + (if (withYear) ", ${day.year}" else "") + (clock?.let { " $it" } ?: "")
        } else {
            // i18n: keep (the chip's fixed date shape, inline-format.json date_mention labels)
            (if (withYear) "${day.year}年" else "") + "${day.monthValue}月${day.dayOfMonth}日（$weekday）" + (clock ?: "")
        }
    }

    /** The fixed words of each language (weekdays Monday first). */
    private enum class Words(
        val yesterday: String,
        val today: String,
        val tomorrow: String,
        val weekdays: List<String>,
        val months: List<String> = emptyList(),
    ) {
        // i18n: keep (the chip's fixed words, inline-format.json date_mention labels)
        JA("昨日", "今日", "明日", listOf("月", "火", "水", "木", "金", "土", "日")),
        EN(
            "Yesterday", "Today", "Tomorrow", listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
            listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        ),
        // i18n: keep (the chip's fixed words, inline-format.json date_mention labels)
        ZH("昨天", "今天", "明天", listOf("周一", "周二", "周三", "周四", "周五", "周六", "周日"));

        companion object {
            /** "en…" English, "zh…" Chinese, anything else Japanese (as the desktop's dateMentions.ts reads it). */
            fun of(locale: String): Words = when {
                locale.startsWith("en") -> EN
                locale.startsWith("zh") -> ZH
                else -> JA
            }
        }
    }
}
