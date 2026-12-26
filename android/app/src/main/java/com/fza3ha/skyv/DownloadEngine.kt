package com.fza3ha.skyv

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

enum class Kind { VIDEO, AUDIO, CONVERT }
enum class TaskState { QUEUED, RUNNING, PAUSED, DONE, ERROR, CANCELLED }

class TaskItem(
    val id: Int,
    val url: String,
    var title: String,
    val kind: Kind,
    val quality: Int? = null,
    val directUrl: String? = null,
    val localUri: Uri? = null,
    val ext: String = "mp4",
    val mime: String = "video/mp4"
) {
    @Volatile var state: TaskState = TaskState.QUEUED
    @Volatile var progress: Float = 0f
    @Volatile var error: String? = null
    @Volatile var outputUri: String? = null
    @Volatile var pauseRequested: Boolean = false
    @Volatile var cancelRequested: Boolean = false
    var partFile: File? = null
}

object DownloadEngine {
    const val MAX_CONCURRENT = 5

    private val executor = Executors.newFixedThreadPool(MAX_CONCURRENT)
    private val nextId = AtomicInteger(1)
    private val tasks = LinkedHashMap<Int, TaskItem>()
    private val resumePriority = mutableListOf<Int>()
    private var appCtx: Context? = null

    private val listeners = mutableSetOf<(TaskItem) -> Unit>()
    fun addListener(l: (TaskItem) -> Unit) { synchronized(listeners) { listeners.add(l) } }
    fun removeListener(l: (TaskItem) -> Unit) { synchronized(listeners) { listeners.remove(l) } }

    fun init(ctx: Context) { if (appCtx == null) appCtx = ctx.applicationContext }
    fun context(): Context = checkNotNull(appCtx) { "engine not init" }

    @Synchronized fun allTasks(): List<TaskItem> = ArrayList(tasks.values)
    @Synchronized fun runningCount(): Int = tasks.values.count { it.state == TaskState.RUNNING }
    @Synchronized fun waitingCount(): Int = tasks.values.count { it.state == TaskState.QUEUED }

    private fun emit(t: TaskItem) {
        val snapshot = synchronized(listeners) { listeners.toList() }
        snapshot.forEach { try { it.invoke(t) } catch (_: Exception) {} }
    }

    @Synchronized
    fun add(url: String, title: String, kind: Kind, quality: Int? = null, directUrl: String? = null,
            localUri: Uri? = null, ext: String = "mp4", mime: String = "video/mp4"): TaskItem {
        val t = TaskItem(nextId.getAndIncrement(), url, title, kind, quality, directUrl, localUri, ext, mime)
        tasks[t.id] = t
        emit(t)
        scheduleLocked()
        return t
    }

    @Synchronized
    private fun scheduleLocked() {
        while (runningCount() < MAX_CONCURRENT) {
            val nextIdPick: Int? = resumePriority.firstOrNull { id ->
                tasks[id]?.state == TaskState.QUEUED
            } ?: tasks.values.firstOrNull { it.state == TaskState.QUEUED }?.id
            if (nextIdPick == null) return
            resumePriority.remove(nextIdPick)
            val t = tasks[nextIdPick] ?: continue
            t.state = TaskState.RUNNING
            t.pauseRequested = false; t.cancelRequested = false
            emit(t)
            executor.execute { runTask(t) }
        }
    }

    fun pause(task: TaskItem) {
        synchronized(this) {
            if (task.state == TaskState.RUNNING || task.state == TaskState.QUEUED) {
                task.pauseRequested = true
                if (task.state == TaskState.QUEUED) { task.state = TaskState.PAUSED; emit(task) }
                // running tasks are flagged; worker stops at next chunk and frees the slot
            }
        }
    }

    fun resume(task: TaskItem) {
        synchronized(this) {
            if (task.state == TaskState.PAUSED || task.state == TaskState.ERROR) {
                task.state = TaskState.QUEUED
                task.pauseRequested = false; task.cancelRequested = false
                task.error = null
                if (!resumePriority.contains(task.id)) resumePriority.add(0, task.id)
                emit(task)
                scheduleLocked()
            }
        }
    }

    fun cancel(task: TaskItem) {
        synchronized(this) {
            task.cancelRequested = true
            if (task.state == TaskState.QUEUED || task.state == TaskState.PAUSED) {
                finishCancelledLocked(task)
            }
            emit(task)
        }
        synchronized(this) { scheduleLocked() }
    }

    @Synchronized
    fun remove(task: TaskItem) {
        if (task.state == TaskState.RUNNING) { task.cancelRequested = true; return }
        tasks.remove(task.id)
        task.partFile?.delete()
        emit(task)
    }

    private fun finishCancelledLocked(t: TaskItem) {
        t.state = TaskState.CANCELLED
        t.partFile?.delete(); t.partFile = null
        resumePriority.remove(t.id)
    }

    private fun runTask(t: TaskItem) {
        try {
            if (t.kind == Kind.CONVERT) runConvertTask(t) else runHttpTask(t)
        } catch (e: Exception) {
            synchronized(this) {
                when {
                    t.cancelRequested -> finishCancelledLocked(t)
                    t.pauseRequested -> { t.state = TaskState.PAUSED; t.pauseRequested = false }
                    else -> { t.state = TaskState.ERROR; t.error = e.message ?: e.javaClass.simpleName }
                }
                emit(t); scheduleLocked()
            }
        }
    }

    // ------------------------------------------------------------------ HTTP

    private fun partFileFor(t: TaskItem): File {
        val dir = File(context().cacheDir, "skyv_parts").apply { mkdirs() }
        val f = File(dir, "task_${t.id}.${t.ext}.part")
        t.partFile = f
        return f
    }

    private fun sanitize(name: String): String =
        name.replace(Regex("[\\\\/:*?\"<>|]"), "_").trim().ifBlank { "skyV" }

    private fun runHttpTask(t: TaskItem) {
        val ctx = context()
        val part = partFileFor(t)
        val targetUrl = t.directUrl ?: t.url
        var conn: HttpURLConnection? = null
        try {
            var attemptGuard = 0
            while (true) {
                if (t.cancelRequested) { synchronized(this) { finishCancelledLocked(t); emit(t); scheduleLocked() }; return }
                if (t.pauseRequested) { synchronized(this) { t.state = TaskState.PAUSED; t.pauseRequested = false; emit(t); scheduleLocked() }; return }

                val existing = if (part.exists()) part.length() else 0L
                conn = URL(targetUrl).openConnection() as HttpURLConnection
                conn.instanceFollowRedirects = true
                conn.connectTimeout = 20000; conn.readTimeout = 30000
                conn.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/124 Mobile Safari/537.36")
                if (existing > 0) conn.setRequestProperty("Range", "bytes=$existing-")
                val code = conn.responseCode
                val append = code == 206 && existing > 0
                if (code !in 200..299) throw IllegalStateException("http_$code")
                val total = when {
                    append -> existing + conn.contentLengthLong.coerceAtLeast(0)
                    conn.contentLengthLong > 0 -> conn.contentLengthLong
                    else -> -1L
                }
                val out = if (append) RandomAccessFile(part, "rw").apply { seek(existing) }
                          else RandomAccessFile(part, "rw").apply { setLength(0) }
                conn.inputStream.use { input ->
                    out.use { raf ->
                        val buf = ByteArray(64 * 1024)
                        var downloaded = if (append) existing else 0L
                        var lastEmit = 0L
                        while (true) {
                            if (t.cancelRequested || t.pauseRequested) break
                            val n = input.read(buf)
                            if (n < 0) break
                            raf.write(buf, 0, n)
                            downloaded += n
                            if (total > 0) t.progress = (downloaded.toFloat() / total).coerceIn(0f, 1f)
                            val now = System.currentTimeMillis()
                            if (now - lastEmit > 150) { lastEmit = now; emit(t) }
                        }
                        raf.channel.force(false)
                    }
                }
                conn.disconnect(); conn = null

                if (t.cancelRequested) { synchronized(this) { finishCancelledLocked(t); emit(t); scheduleLocked() }; return }
                if (t.pauseRequested) { synchronized(this) { t.state = TaskState.PAUSED; t.pauseRequested = false; emit(t); scheduleLocked() }; return }

                // complete?
                val done = if (total > 0) part.length() >= total else true
                if (done) {
                    val uri = saveToDownloads(ctx, part, sanitize(t.title) + "." + t.ext, t.mime)
                    synchronized(this) {
                        t.outputUri = uri?.toString(); t.state = TaskState.DONE; t.progress = 1f
                        t.partFile = null; part.delete()
                        emit(t); scheduleLocked()
                        if (Prefs(ctx).openAfter && uri != null) { /* activity listener opens */ }
                    }
                    return
                }
                if (++attemptGuard > 3) throw IllegalStateException("incomplete")
            }
        } finally {
            try { conn?.disconnect() } catch (_: Exception) {}
        }
    }

    private fun runConvertTask(t: TaskItem) {
        val ctx = context()
        val uri = t.localUri ?: throw IllegalStateException("no_file")
        val out = partFileFor(t) // .m4a part
        val ok = Converter.convert(ctx, uri, out, onProgress = { p -> t.progress = p; emit(t) }) {
            t.pauseRequested || t.cancelRequested
        }
        synchronized(this) {
            when {
                t.cancelRequested -> finishCancelledLocked(t)
                t.pauseRequested -> { t.state = TaskState.PAUSED; t.pauseRequested = false }
                !ok -> { t.state = TaskState.PAUSED }
                else -> {
                    val saved = saveToDownloads(ctx, out, sanitize(t.title) + ".m4a", "audio/mp4")
                    t.outputUri = saved?.toString(); t.state = TaskState.DONE; t.progress = 1f
                    t.partFile = null; out.delete()
                }
            }
            emit(t); scheduleLocked()
        }
    }

    private fun saveToDownloads(ctx: Context, file: File, displayName: String, mime: String): Uri? {
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, displayName)
            put(MediaStore.Downloads.MIME_TYPE, mime)
            put(MediaStore.Downloads.RELATIVE_PATH, "Download/skyV")
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = ctx.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return null
        ctx.contentResolver.openOutputStream(uri)?.use { out ->
            FileInputStream(file).use { it.copyTo(out) }
        }
        values.clear(); values.put(MediaStore.Downloads.IS_PENDING, 0)
        ctx.contentResolver.update(uri, values, null, null)
        return uri
    }
}
