package com.fza3ha.skyv

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale

class MainActivity : Activity() {

    private lateinit var prefs: Prefs
    private lateinit var pal: Palette
    private var lang: String = "ar"
    private val mainHandler = Handler(Looper.getMainLooper())

    private var mode: Kind = Kind.VIDEO
    private var localUri: Uri? = null
    private var lastProbe: Probe? = null
    private var lastProbeUrl: String = ""
    private var qualities: List<Int> = listOf(0)

    // views
    private lateinit var urlInput: EditText
    private lateinit var pasteBtn: Button
    private lateinit var pickBtn: Button
    private lateinit var localNameLbl: TextView
    private val modeBtns: MutableMap<Kind, Button> = mutableMapOf()
    private lateinit var qualitySpinner: Spinner
    private lateinit var qualityRow: LinearLayout
    private lateinit var addBtn: Button
    private lateinit var msgLbl: TextView
    private lateinit var queueBox: LinearLayout
    private lateinit var countsLbl: TextView
    private lateinit var themeBtn: Button
    private lateinit var langBtn: Button
    private lateinit var contactBtn: TextView
    private lateinit var updateBtn: Button
    private var updBlocked: Boolean = false
    private var updLatest: String = ""
    private var updUrl: String? = null
    private var updEpoch: Long = 0L

    private data class Card(val root: LinearLayout, val status: TextView, val pct: TextView,
                            val bar: ProgressBar, val action: Button, val cancel: Button, val badge: TextView)
    private val cards = mutableMapOf<Int, Card>()
    private val openedIds = mutableSetOf<Int>()
    private var probeSeq = 0

    private val engineListener: (TaskItem) -> Unit = { task ->
        mainHandler.post { updateTaskUi(task) }
    }

    override fun attachBaseContext(newBase: Context) {
        val lang = Prefs(newBase).lang
        val locale = Locale(lang)
        Locale.setDefault(locale)
        val config = Configuration(newBase.resources.configuration)
        config.setLocale(locale)
        super.attachBaseContext(newBase.createConfigurationContext(config))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        lang = prefs.lang
        pal = Palettes.of(prefs.themeMode)
        DownloadEngine.init(this)

        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 7)
        }
        setContentView(buildUi())
        DownloadEngine.addListener(engineListener)
        DownloadEngine.allTasks().forEach { updateTaskUi(it) }
        updateCounts()
        checkForUpdate()
    }

    override fun onDestroy() {
        DownloadEngine.removeListener(engineListener)
        super.onDestroy()
    }

    private fun s(ar: String, en: String): String = if (lang == "ar") ar else en

    // ------------------------------------------------------------------ UI builders

    private fun label(text: String, size: Float = 14f, col: Int = color(pal.text), bold: Boolean = false): TextView {
        val t = TextView(this)
        t.text = text; t.textSize = size; t.setTextColor(col)
        if (bold) t.typeface = Typeface.DEFAULT_BOLD
        return t
    }

    private fun pillButton(text: String, bg: Int, fg: Int, size: Float = 14f): Button {
        val b = Button(this)
        b.text = text; b.textSize = size; b.setTextColor(fg)
        b.typeface = Typeface.DEFAULT_BOLD
        b.background = pillBg(bg, ColorTransparentLine, this)
        b.isAllCaps = false
        b.setPadding(dp(14f), dp(8f), dp(14f), dp(8f))
        return b
    }

    private val ColorTransparentLine: Int get() = android.graphics.Color.TRANSPARENT

    private fun cardBox(): LinearLayout {
        val l = LinearLayout(this)
        l.orientation = LinearLayout.VERTICAL
        l.background = roundedBg(color(pal.panel), color(pal.line), 20f, this)
        l.setPadding(dp(16f), dp(16f), dp(16f), dp(16f))
        return l
    }

    private fun buildUi(): View {
        // Translucent background tinted with the mode's BG: wallpaper hints
        // through (glassy, like desktop) while text stays readable in BOTH
        // modes. Fully transparent broke light mode (dark text on wallpaper).
        window.decorView.setBackgroundColor(Color.TRANSPARENT)
        window.statusBarColor = Color.TRANSPARENT
        window.navigationBarColor = Color.TRANSPARENT
        if (Build.VERSION.SDK_INT >= 30) {
            val mask = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            window.insetsController?.setSystemBarsAppearance(
                if (prefs.themeMode == "light") mask else 0, mask
            )
        }
        val root = LinearLayout(this)
        root.orientation = LinearLayout.VERTICAL
        // Explicit direction for EVERYTHING: Arabic RTL (right-to-left),
        // English LTR (left-to-right), regardless of device locale quirks.
        root.layoutDirection = if (lang == "ar") View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR
        root.setBackgroundColor(translucent(pal.bg, 205))

        // ---- header
        val header = LinearLayout(this)
        header.orientation = LinearLayout.HORIZONTAL
        header.gravity = Gravity.CENTER_VERTICAL
        header.setPadding(dp(16f), dp(14f), dp(16f), dp(10f))
        val logo = ImageView(this)
        logo.setImageResource(R.drawable.logo)
        logo.contentDescription = "skyV"
        logo.layoutParams = LinearLayout.LayoutParams(dp(42f), dp(42f)).apply { marginEnd = dp(10f) }
        header.addView(logo)

        val titles = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        titles.addView(label("skyV", 24f, color(pal.text), bold = true))
        val subtitle = label(s("تحميل وتحويل الوسائط — باحترافية", "Media downloader & converter"), 12f, color(pal.muted))
        subtitle.maxLines = 1
        subtitle.ellipsize = android.text.TextUtils.TruncateAt.END
        titles.addView(subtitle)
        header.addView(titles, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))

        langBtn = pillButton(if (lang == "ar") "EN" else "عربي", color(pal.btn), color(pal.text), 13f)
        langBtn.setOnClickListener {
            prefs.lang = if (lang == "ar") "en" else "ar"
            recreate()
        }
        header.addView(langBtn)

        // Update icon next to the language button: hidden until an update
        // is available (see checkForUpdate), then tappable to update.
        updateBtn = pillButton("⬇", color(pal.accent), color(pal.onAccent), 16f)
        updateBtn.layoutParams = LinearLayout.LayoutParams(dp(48f), dp(40f)).apply { marginStart = dp(8f) }
        updateBtn.visibility = View.GONE
        updateBtn.setOnClickListener { showUpdatePrompt() }
        header.addView(updateBtn)

        themeBtn = pillButton(if (prefs.themeMode == "light") "☾" else "☀", color(pal.btn), color(pal.accent), 16f)
        themeBtn.layoutParams = LinearLayout.LayoutParams(dp(48f), dp(40f)).apply { setMargins(dp(8f), 0, 0, 0) }
        themeBtn.setOnClickListener {
            prefs.themeMode = if (prefs.themeMode == "dark") "light" else "dark"
            recreate()
        }
        header.addView(themeBtn)
        root.addView(header)

        // ---- scroll content
        val scroll = ScrollView(this)
        scroll.setFillViewport(true)
        val content = LinearLayout(this)
        content.orientation = LinearLayout.VERTICAL
        content.setPadding(dp(16f), dp(8f), dp(16f), dp(16f))
        scroll.addView(content)
        root.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))

        content.addView(label(s("تحميل جديد", "New Download"), 20f, color(pal.text), bold = true))
        content.addView(label(s("ألصق رابط فيديو أو أغنية، أو حوّل ملف فيديو محلي إلى صوت.", "Paste a video or song link, or convert a local video to audio."), 13f, color(pal.muted)))

        // ---- form card
        val form = cardBox()
        form.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(14f), 0, dp(14f)) }
        content.addView(form)

        form.addView(label(s("رابط الفيديو / الأغنية", "Video / audio link"), 13f, color(pal.muted), bold = true))
        val inputRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        urlInput = EditText(this)
        urlInput.hint = "https://…"
        urlInput.setHintTextColor(color(pal.muted))
        urlInput.setTextColor(color(pal.text))
        urlInput.background = roundedBg(color(pal.field), color(pal.line), 14f, this)
        urlInput.setPadding(dp(12f), dp(10f), dp(12f), dp(10f))
        urlInput.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        urlInput.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        inputRow.addView(urlInput)
        pasteBtn = pillButton(s("لصق", "Paste"), color(pal.accent), color(pal.onAccent), 14f)
        pasteBtn.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(dp(8f), 0, 0, 0) }
        pasteBtn.setOnClickListener { performInputAction() }
        inputRow.addView(pasteBtn)
        form.addView(inputRow)

        localNameLbl = label("", 12f, color(pal.muted))
        pickBtn = pillButton(s("اختر ملف فيديو محلي", "Choose a local video file"), color(pal.btn), color(pal.text), 14f)
        pickBtn.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(10f), 0, 0) }
        pickBtn.visibility = View.GONE
        pickBtn.setOnClickListener { pickLocalVideo() }
        form.addView(pickBtn); form.addView(localNameLbl)

        form.addView(label(s("نوع التحميل", "Download type"), 13f, color(pal.muted), bold = true).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(16f), 0, dp(6f)) }
        })
        val modesRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val modeLabels = mapOf(
            Kind.VIDEO to s("فيديو", "Video"),
            Kind.AUDIO to s("صوت MP3", "MP3 Audio"),
            Kind.CONVERT to s("تحويل ملف", "Convert file")
        )
        for ((kind, text) in modeLabels) {
            val b = pillButton(text, color(pal.btn), color(pal.muted), 14f)
            b.layoutParams = LinearLayout.LayoutParams(0, dp(44f), 1f).apply { if (kind != Kind.VIDEO) setMargins(dp(6f), 0, 0, 0) }
            b.setOnClickListener { setMode(kind) }
            modesRow.addView(b); modeBtns[kind] = b
        }
        form.addView(modesRow)

        qualityRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(14f), 0, 0) }
        }
        qualityRow.addView(label(s("الجودة", "Quality"), 13f, color(pal.muted), bold = true))
        qualitySpinner = Spinner(this)
        qualitySpinner.background = roundedBg(color(pal.field), color(pal.line), 12f, this)
        qualitySpinner.setPadding(dp(10f), dp(6f), dp(10f), dp(6f))
        qualitySpinner.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { setMargins(dp(10f), 0, 0, 0) }
        qualityRow.addView(qualitySpinner)
        form.addView(qualityRow)

        form.addView(label(s("مجلد الحفظ: التنزيلات / skyV", "Save to: Downloads / skyV"), 12f, color(pal.muted)).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(12f), 0, 0) }
        })

        val openAfterCb = CheckBox(this)
        openAfterCb.text = s("فتح الملف تلقائيًا بعد التحميل", "Open file automatically when done")
        openAfterCb.setTextColor(color(pal.text)); openAfterCb.textSize = 13f
        openAfterCb.isChecked = prefs.openAfter
        openAfterCb.buttonTintList = ColorStateList.valueOf(color(pal.accent))
        openAfterCb.setOnCheckedChangeListener { _, checked -> prefs.openAfter = checked }
        form.addView(openAfterCb)

        msgLbl = label("", 13f, color(pal.muted))
        msgLbl.setPadding(0, dp(6f), 0, 0)
        form.addView(msgLbl)

        addBtn = pillButton(s("＋  إضافة إلى قائمة التحميل", "＋  Add to download list"), color(pal.accent), color(pal.onAccent), 16f)
        addBtn.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(54f)).apply { setMargins(0, dp(14f), 0, 0) }
        addBtn.setOnClickListener { addToQueue() }
        form.addView(addBtn)

        setMode(Kind.VIDEO, initial = true)
        applyQualities(listOf(0), 0)
        urlInput.addTextChangedListener(object : TextWatcher {
            override fun afterTextChanged(e: Editable?) {}
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) { scheduleProbe(s?.toString()?.trim().orEmpty()) }
        })

        // ---- queue header
        val qHead = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val qTitle = label(s("قائمة التحميل", "Download Queue"), 20f, color(pal.text), bold = true)
        qTitle.maxLines = 1
        qHead.addView(qTitle, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        countsLbl = label("", 12f, color(pal.muted))
        qHead.addView(countsLbl)
        content.addView(qHead)

        queueBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        content.addView(queueBox)
        if (DownloadEngine.allTasks().isEmpty()) {
            val empty = label(s("لا توجد تحميلات بعد\nأضف رابطًا من الأعلى لتبدأ", "No downloads yet\nAdd a link above to start"), 14f, color(pal.muted))
            empty.gravity = Gravity.CENTER
            empty.setPadding(0, dp(36f), 0, dp(36f))
            queueBox.addView(empty)
        }

        content.addView(label(s("• حتى 5 تحميلات معًا والباقي في الانتظار بالترتيب\n• إيقاف مؤقت / استئناف / إلغاء لكل ملف على حدة", "• Up to 5 downloads at once; the rest wait in order\n• Pause / resume / cancel each file independently"), 12f, color(pal.muted)).apply {
            setPadding(0, dp(18f), 0, 0)
        })

        // ---- footer
        val footer = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16f), dp(10f), dp(16f), dp(12f))
        }
        // Three zones: version at start side, contact pill centered,
        // "Created by FZA3HA" at the end side.
        footer.addView(label("skyV v2.0.0", 11f, color(pal.muted)))
        val contactCenter = android.widget.FrameLayout(this)
        footer.addView(contactCenter, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        contactBtn = TextView(this)
        contactBtn.text = s("تواصل مع المطور", "Contact the developer")
        contactBtn.textSize = 13f; contactBtn.typeface = Typeface.DEFAULT_BOLD
        contactBtn.setTextColor(color(pal.accent))
        contactBtn.background = pillBg(color(pal.btn), color(pal.accent), this)
        contactBtn.setPadding(dp(14f), dp(6f), dp(14f), dp(6f))
        contactBtn.setOnTouchListener { v, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> { v.background = pillBg(color(pal.accent), color(pal.accent), this@MainActivity); contactBtn.setTextColor(color(pal.onAccent)) }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> { v.background = pillBg(color(pal.btn), color(pal.accent), this@MainActivity); contactBtn.setTextColor(color(pal.accent)) }
            }
            if (e.action == MotionEvent.ACTION_UP) openContact()
            true
        }
        contactBtn.layoutParams = android.widget.FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER
        )
        contactCenter.addView(contactBtn)
        footer.addView(label("Created by FZA3HA", 11f, color(pal.muted)))
        root.addView(footer)
        return root
    }

    // ------------------------------------------------------------------ state / actions

    private fun setMsg(text: String, col: Int = color(pal.muted)) {
        if (::msgLbl.isInitialized) { msgLbl.text = text; msgLbl.setTextColor(col) }
    }

    private fun setMode(kind: Kind, initial: Boolean = false) {
        mode = kind
        for ((k, b) in modeBtns) {
            val active = k == kind
            b.background = pillBg(if (active) color(pal.accent) else color(pal.btn), color(pal.line), this)
            b.setTextColor(if (active) color(pal.onAccent) else color(pal.muted))
        }
        if (::pickBtn.isInitialized) {
            pickBtn.visibility = if (kind == Kind.CONVERT) View.VISIBLE else View.GONE
            pasteBtn.text = if (kind == Kind.CONVERT) s("تصفح", "Browse") else s("لصق", "Paste")
            urlInput.visibility = if (kind == Kind.CONVERT) View.GONE else View.VISIBLE
            qualityRow.visibility = if (kind == Kind.VIDEO) View.VISIBLE else View.GONE
        }
        if (!initial) { lastProbe = null; lastProbeUrl = ""; applyQualities(listOf(0), 0) }
    }

    private fun applyQualities(list: List<Int>, selectedIndex: Int) {
        qualities = list
        if (!::qualitySpinner.isInitialized) return
        val labels = list.map { if (it == 0) s("أعلى جودة متاحة", "Best available") else "${it}p" }
        val textCol = color(pal.text)
        val adapter = object : ArrayAdapter<String>(this, android.R.layout.simple_spinner_item, labels) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
                val v = super.getView(position, convertView, parent)
                (v as? TextView)?.setTextColor(textCol)
                return v
            }
        }
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        qualitySpinner.adapter = adapter
        if (selectedIndex in list.indices) qualitySpinner.setSelection(selectedIndex)
    }

    private fun scheduleProbe(url: String) {
        if (mode == Kind.CONVERT) return
        val seq = ++probeSeq
        mainHandler.postDelayed({
            if (seq != probeSeq || mode == Kind.CONVERT) return@postDelayed
            if (!url.startsWith("http")) return@postDelayed
            if (url == lastProbeUrl && lastProbe != null && mode == Kind.VIDEO) return@postDelayed
            Thread {
                try {
                    val p = Extractor.probe(url)
                    mainHandler.post {
                        if (seq != probeSeq) return@post
                        lastProbe = p; lastProbeUrl = url
                        if (p.isMusic && mode == Kind.VIDEO) {
                            setMode(Kind.AUDIO)
                            setMsg(s("تم اكتشاف أنها أغنية — اخترنا صوت MP3 تلقائيًا", "Detected a song — switched to MP3 audio automatically"), color(pal.accent))
                        }
                        val hs = p.videoByHeight.keys.sortedDescending()
                        applyQualities(if (hs.isEmpty()) listOf(0) else hs, 0)
                    }
                } catch (_: Exception) { /* silent probe like desktop fetch */ }
            }.start()
        }, 700)
    }

    private fun performInputAction() {
        if (mode == Kind.CONVERT) { pickLocalVideo(); return }
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val text = cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString()
        if (urlInput.text.isBlank() && !text.isNullOrBlank()) {
            urlInput.setText(text.trim()); urlInput.setSelection(text.trim().length)
        } else if (urlInput.text.isNotBlank()) {
            urlInput.text.clear()
        } else {
            setMsg(s("الحافظة فارغة", "Clipboard is empty"))
        }
    }

    private fun pickLocalVideo() {
        val intent = Intent(Intent.ACTION_GET_CONTENT).apply {
            type = "video/*"; addCategory(Intent.CATEGORY_OPENABLE)
        }
        @Suppress("DEPRECATION")
        startActivityForResult(intent, REQ_PICK)
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ_PICK && resultCode == RESULT_OK) {
            localUri = data?.data
            localNameLbl.text = localUri?.let { displayName(it) }
            if (localUri != null) setMsg(s("تم اختيار الملف", "File selected"), color(pal.green))
        }
    }

    private fun displayName(uri: Uri): String? {
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) return c.getString(0)
        }
        return uri.lastPathSegment
    }

    private fun addToQueue() {
        if (updBlocked) {
            setMsg(s("التحميل والتحويل متوقفان — حدّث التطبيق أولًا (الأيقونة فوق).", "Downloads and conversions are blocked — update the app first (icon above)."), color(pal.red))
            showUpdatePrompt()
            return
        }
        if (mode == Kind.CONVERT) {
            val uri = localUri ?: run { setMsg(s("اختر ملف فيديو موجودًا أولًا", "Choose a video file first")); return }
            val name = displayName(uri)?.substringBeforeLast('.', "video") ?: "video"
            startDownloadService()
            DownloadEngine.add("", name, Kind.CONVERT, localUri = uri, ext = "m4a", mime = "audio/mp4")
            refreshQueueList()
            return
        }
        val url = urlInput.text.toString().trim()
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            setMsg(s("أدخل رابطًا صحيحًا يبدأ بـ http/https", "Enter a valid http/https link")); return
        }
        setMsg(s("جاري فحص الرابط...", "Checking the link..."))
        Thread {
            try {
                val isSpotifyPlaylist = url.contains("/playlist/") || url.contains("/album/")
                if (isSpotifyPlaylist && mode == Kind.AUDIO) {
                    val probes = Extractor.probeList(url)
                    val ok = probes.filter { it.audioUrl != null }
                    mainHandler.post {
                        if (ok.isEmpty()) setMsg(s("لم يُعثر على الأغنية على مصدر عام", "No public source found for the track"), color(pal.red))
                        else {
                            startDownloadService()
                            ok.forEach { p ->
                                DownloadEngine.add(url, p.title ?: "Spotify track", Kind.AUDIO,
                                    directUrl = p.audioUrl, ext = extFor(p.mime, true), mime = p.mime ?: "audio/mp4")
                            }
                            setMsg(s("تمت إضافة ${ok.size} أغنية إلى قائمة التحميل", "${ok.size} tracks added to the download list"), color(pal.green))
                            refreshQueueList()
                        }
                    }
                    return@Thread
                }
                var p = if (url == lastProbeUrl) lastProbe else null
                if (p == null) { p = Extractor.probe(url); lastProbe = p; lastProbeUrl = url }
                val probe = p!!
                mainHandler.post {
                    val quality: Int? = if (mode == Kind.VIDEO) qualities.getOrNull(qualitySpinner.selectedItemPosition) else null
                    val direct: String?
                    val ext: String; val mime: String
                    if (mode == Kind.AUDIO) {
                        direct = probe.audioUrl
                        if (direct == null) { setMsg(s("لم يُعثر على مسار صوت", "No audio stream found"), color(pal.red)); return@post }
                        ext = extFor(probe.mime, true); mime = probe.mime ?: "audio/mp4"
                    } else {
                        val byH = probe.videoByHeight
                        direct = (quality?.let { byH[it] }) ?: byH.keys.maxOrNull()?.let { byH[it] } ?: byH[0]
                        if (direct == null) { setMsg(s("لم يُعثر على مسار فيديو", "No video stream found"), color(pal.red)); return@post }
                        ext = extFor(probe.mime, false); mime = probe.mime ?: "video/mp4"
                    }
                    val title = probe.title?.ifBlank { null }
                        ?: probe.filename?.substringBeforeLast('.')
                        ?: (URL(url).host.ifBlank { "skyV" })
                    startDownloadService()
                    DownloadEngine.add(url, sanitizeTitle(title), mode, quality = quality, directUrl = direct, ext = ext, mime = mime)
                    setMsg(s("تمت الإضافة إلى قائمة التحميل", "Added to the download list"), color(pal.green))
                    refreshQueueList()
                }
            } catch (e: Exception) {
                mainHandler.post { setMsg(errorText(e.message), color(pal.red)) }
            }
        }.start()
    }

    private fun extFor(mime: String?, audio: Boolean): String = when {
        mime?.contains("webm") == true -> "webm"
        mime?.contains("mp4") == true -> if (audio) "m4a" else "mp4"
        mime?.contains("mpeg") == true -> "mp3"
        mime?.contains("ogg") == true || mime?.contains("opus") == true -> "opus"
        else -> if (audio) "m4a" else "mp4"
    }

    private fun sanitizeTitle(t: String): String = t.replace(Regex("[\\\\/:*?\"<>|]"), "_").trim().ifBlank { "skyV" }

    private fun errorText(code: String?): String = when (code) {
        "unsupported_link" -> s("الرابط غير مدعوم مباشرة", "This link is not directly supported")
        "youtube_id" -> s("تعذر قراءة رابط YouTube", "Could not read the YouTube link")
        "youtube_no_stream", "youtube_empty" -> s("تعذر جلب الجودات — تحقق من الرابط", "Could not fetch qualities — check the link")
        "spotify_meta" -> s("تعذر قراءة رابط Spotify", "Could not read the Spotify link")
        "spotify_not_found" -> s("لم يُعثر على الأغنية على مصدر عام", "No public source found for the track")
        "soundcloud_unsupported" -> s("تعذر قراءة رابط SoundCloud", "Could not read the SoundCloud link")
        "no_audio" -> s("الملف لا يحتوي على صوت", "The file has no audio")
        else -> s("حدث خطأ: ${code ?: "unknown"}", "Error: ${code ?: "unknown"}")
    }

    private fun startDownloadService() {
        val intent = Intent(this, DownloadService::class.java)
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent) else startService(intent)
    }

    // ------------------------------------------------------------------ queue UI

    private fun refreshQueueList() {
        queueBox.removeAllViews(); cards.clear()
        val tasks = DownloadEngine.allTasks()
        if (tasks.isEmpty()) {
            val empty = label(s("لا توجد تحميلات بعد\nأضف رابطًا من الأعلى لتبدأ", "No downloads yet\nAdd a link above to start"), 14f, color(pal.muted))
            empty.gravity = Gravity.CENTER; empty.setPadding(0, dp(36f), 0, dp(36f))
            queueBox.addView(empty)
        } else tasks.forEach { updateTaskUi(it) }
        updateCounts()
    }

    private fun updateCounts() {
        if (!::countsLbl.isInitialized) return
        countsLbl.text = s(
            "قيد التحميل ${DownloadEngine.runningCount()}/${DownloadEngine.MAX_CONCURRENT} · في الانتظار ${DownloadEngine.waitingCount()}",
            "Active ${DownloadEngine.runningCount()}/${DownloadEngine.MAX_CONCURRENT} · Waiting ${DownloadEngine.waitingCount()}"
        )
    }

    private fun stateText(t: TaskItem): String = when (t.state) {
        TaskState.QUEUED -> s("في الانتظار", "Waiting")
        TaskState.RUNNING -> if (t.kind == Kind.CONVERT) s("جاري التحويل", "Converting") else s("جاري التحميل", "Downloading")
        TaskState.PAUSED -> s("متوقف مؤقتًا", "Paused")
        TaskState.DONE -> s("تم بنجاح", "Done")
        TaskState.ERROR -> s("فشل", "Failed")
        TaskState.CANCELLED -> s("تم الإلغاء", "Cancelled")
    }

    private fun updateTaskUi(task: TaskItem) {
        if (!::queueBox.isInitialized) return
        var card = cards[task.id]
        if (card == null) {
            if (queueBox.childCount == 1 && DownloadEngine.allTasks().size >= 1 && cards.isEmpty()) {
                // remove the initial empty placeholder if present
                if (queueBox.getChildAt(0) is TextView) queueBox.removeAllViews()
            }
            card = buildCard(task)
            cards[task.id] = card
            queueBox.addView(card.root)
        }
        card.status.text = if (task.state == TaskState.ERROR) "${stateText(task)}: ${task.error ?: ""}" else stateText(task)
        card.status.setTextColor(when (task.state) {
            TaskState.DONE -> color(pal.green)
            TaskState.ERROR, TaskState.CANCELLED -> color(pal.red)
            TaskState.PAUSED -> color(pal.muted)
            else -> color(pal.muted)
        })
        val pct = (task.progress * 100).toInt()
        card.pct.text = "$pct%"
        card.bar.progress = pct
        card.bar.progressTintList = ColorStateList.valueOf(when (task.state) {
            TaskState.DONE -> color(pal.green)
            TaskState.ERROR, TaskState.CANCELLED -> color(pal.red)
            TaskState.PAUSED -> color(pal.muted)
            else -> color(pal.accent)
        })
        card.action.text = when (task.state) {
            TaskState.RUNNING -> s("إيقاف مؤقت", "Pause")
            TaskState.PAUSED, TaskState.ERROR -> s("استئناف", "Resume")
            TaskState.DONE -> s("فتح", "Open")
            TaskState.QUEUED -> s("في الانتظار", "Waiting")
            TaskState.CANCELLED -> s("إزالة", "Remove")
        }
        if (task.state == TaskState.DONE) card.cancel.visibility = View.GONE else card.cancel.visibility = View.VISIBLE
        card.badge.text = when (task.kind) {
            Kind.AUDIO -> "MP3"
            Kind.CONVERT -> s("فيديو ← صوت", "Video → Audio")
            Kind.VIDEO -> if (task.quality != null && task.quality > 0) "MP4 · ${task.quality}p" else "MP4"
        }
        updateCounts()
        if (task.state == TaskState.DONE && task.id !in openedIds) {
            openedIds.add(task.id)
            if (prefs.openAfter) openTask(task)
        }
    }

    private fun buildCard(task: TaskItem): Card {
        val rootCard = LinearLayout(this)
        rootCard.orientation = LinearLayout.VERTICAL
        rootCard.background = roundedBg(color(pal.field), color(pal.line), 16f, this)
        rootCard.setPadding(dp(14f), dp(12f), dp(14f), dp(12f))
        rootCard.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, 0, 0, dp(10f)) }

        val top = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val title = label(task.title, 14f, color(pal.text), bold = true)
        title.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        top.addView(title)
        val badge = label("", 11f, color(pal.accent), bold = true)
        badge.background = pillBg(color(pal.btn), color(pal.line), this)
        badge.setPadding(dp(8f), dp(3f), dp(8f), dp(3f))
        top.addView(badge)
        rootCard.addView(top)

        val mid = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val status = label("", 12f, color(pal.muted))
        status.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        mid.addView(status)
        val pct = label("0%", 12f, color(pal.text), bold = true)
        mid.addView(pct)
        rootCard.addView(mid)

        val bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal)
        bar.max = 100; bar.progress = 0
        bar.progressTintList = ColorStateList.valueOf(color(pal.accent))
        bar.backgroundTintList = ColorStateList.valueOf(color(pal.line))
        bar.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(8f)).apply { setMargins(0, dp(6f), 0, dp(8f)) }
        rootCard.addView(bar)

        val btnRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val action = pillButton("", color(pal.btn), color(pal.text), 13f)
        action.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        action.setOnClickListener {
            when (task.state) {
                TaskState.RUNNING -> DownloadEngine.pause(task)
                TaskState.PAUSED, TaskState.ERROR -> DownloadEngine.resume(task)
                TaskState.DONE -> openTask(task)
                TaskState.CANCELLED -> { DownloadEngine.remove(task); cards.remove(task.id)?.root?.let { queueBox.removeView(it) }; refreshQueueList() }
                TaskState.QUEUED -> DownloadEngine.pause(task)
            }
        }
        btnRow.addView(action)
        val cancel = pillButton(s("إلغاء", "Cancel"), color(pal.btn), color(pal.red), 13f)
        cancel.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(dp(8f), 0, 0, 0) }
        cancel.setOnClickListener {
            DownloadEngine.cancel(task)
            cards.remove(task.id)?.root?.let { queueBox.removeView(it) }
            refreshQueueList()
        }
        btnRow.addView(cancel)
        rootCard.addView(btnRow)
        return Card(rootCard, status, pct, bar, action, cancel, badge)
    }

    private fun openTask(task: TaskItem) {
        val uriStr = task.outputUri ?: return
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(Uri.parse(uriStr), task.mime)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try { startActivity(intent) } catch (_: Exception) {
            Toast.makeText(this, s("تعذر فتح الملف", "Could not open the file"), Toast.LENGTH_SHORT).show()
        }
    }

    private fun openContact() {
        try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://fza3ha.github.io/"))) } catch (_: Exception) {}
    }

    // ------------------------------------------------------------------ auto-update

    private fun checkForUpdate() {
        Thread {
            try {
                val c = URL("https://api.github.com/repos/FZA3HA/skyV/releases/latest").openConnection() as HttpURLConnection
                c.setRequestProperty("User-Agent", "skyV-android")
                if (c.responseCode != 200) return@Thread
                val body = c.inputStream.bufferedReader().readText()
                val rel = JSONObject(body)
                val latest = rel.optString("tag_name").removePrefix("skyV_v").removePrefix("v")
                val pkgInfo = packageManager.getPackageInfo(packageName, 0)
                val current = pkgInfo.versionName ?: "0.0.0"
                fun key(v: String) = v.split('.').map { it.toIntOrNull() ?: 0 }
                val a = key(latest); val b = key(current)
                var newer = false
                for (i in 0 until maxOf(a.size, b.size)) {
                    val x = a.getOrElse(i) { 0 }; val y = b.getOrElse(i) { 0 }
                    if (x != y) { newer = x > y; break }
                }
                // Also treat a replaced release asset as an update: our published
                // builds keep versionName 2.0.0, so compare asset updated_at with
                // the installed package's last-update time (and a seen marker).
                var assetUrl: String? = null
                var assetEpoch = 0L
                val assets = rel.optJSONArray("assets")
                if (assets != null) {
                    for (i in 0 until assets.length()) {
                        val asset = assets.optJSONObject(i) ?: continue
                        if (asset.optString("name").equals("skyV.apk", ignoreCase = true)) {
                            assetUrl = asset.optString("browser_download_url").takeIf { it.isNotBlank() }
                            assetEpoch = parseIso(asset.optString("updated_at"))
                            break
                        }
                    }
                }
                val sp = getSharedPreferences("skyV", MODE_PRIVATE)
                val seen = sp.getLong("upd_seen", 0L)
                val assetNewer = assetEpoch > pkgInfo.lastUpdateTime && assetEpoch != seen && assetEpoch > 0L
                if (!newer && !assetNewer) return@Thread
                val downloadUrl = assetUrl ?: rel.optString("html_url")
                // Blocked only when this asset is NEWER than the one already
                // declined (seen > 0): the user skipped one update and yet
                // another arrived, so downloads/conversions stop until updated.
                val blocked = assetEpoch > seen && seen > 0L && assetEpoch > pkgInfo.lastUpdateTime
                mainHandler.post {
                    updLatest = latest; updUrl = downloadUrl; updEpoch = assetEpoch
                    updBlocked = blocked
                    if (::updateBtn.isInitialized) updateBtn.visibility = View.VISIBLE
                    showUpdatePrompt()
                }
            } catch (_: Exception) { /* offline etc: silent, like desktop check */ }
        }.start()
    }

    private fun showUpdatePrompt() {
        if (updUrl == null && updLatest.isBlank()) return
        val sp = getSharedPreferences("skyV", MODE_PRIVATE)
        val blocked = updBlocked
        val message = if (blocked) {
            s("يوجد تحديث أحدث على الجهاز. التحميل والتحويل متوقفان حتى تحديث التطبيق.\nهل تريد التحديث الآن؟",
              "A newer update is available. Downloads and conversions are paused until you update the app.\nUpdate now?")
        } else {
            s("يوجد تحديث جديد ($updLatest) متاح.\nهل تريد تنزيله وتثبيته الآن؟",
              "A new update ($updLatest) is available.\nDownload and install it now?")
        }
        AlertDialog.Builder(this)
            .setTitle(s("تحديث skyV", "skyV update"))
            .setMessage(message)
            .setPositiveButton(s("تنزيل وتثبيت", "Download & install")) { _, _ ->
                if (updEpoch > 0L) sp.edit().putLong("upd_seen", updEpoch).apply()
                val u = updUrl
                if (u != null) downloadUpdateApk(u)
            }
            .setNegativeButton(s("لاحقًا", "Later")) { _, _ ->
                // Remember this generation only when not blocked; a newer
                // asset later re-prompts and then blocks until updated.
                if (!blocked && updEpoch > 0L) sp.edit().putLong("upd_seen", updEpoch).apply()
            }
            .show()
    }

    private fun parseIso(iso: String): Long {
        if (iso.isBlank()) return 0L
        val fmt = java.text.SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        fmt.timeZone = java.util.TimeZone.getTimeZone("UTC")
        return try { fmt.parse(iso)?.time ?: 0L } catch (_: Exception) { 0L }
    }

    private fun downloadUpdateApk(url: String) {
        val bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal)
        bar.max = 100
        val dialog = AlertDialog.Builder(this)
            .setTitle(s("جاري تنزيل التحديث...", "Downloading update..."))
            .setView(bar)
            .setCancelable(false)
            .create()
        dialog.show()
        Thread {
            try {
                val dir = java.io.File(cacheDir, "updates").apply { mkdirs() }
                val outFile = java.io.File(dir, "skyv-update.apk")
                val conn = URL(url).openConnection() as HttpURLConnection
                conn.instanceFollowRedirects = true
                conn.connectTimeout = 20000; conn.readTimeout = 60000
                conn.setRequestProperty("User-Agent", "skyV-android")
                if (conn.responseCode != 200) throw IllegalStateException("http_" + conn.responseCode)
                val total = conn.contentLengthLong
                var done = 0L
                conn.inputStream.use { input ->
                    outFile.outputStream().use { out ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n); done += n
                            if (total > 0) {
                                val pct = (done * 100 / total).toInt()
                                mainHandler.post { bar.progress = pct }
                            }
                        }
                    }
                }
                conn.disconnect()
                mainHandler.post {
                    dialog.dismiss()
                    openApkInstaller(outFile)
                }
            } catch (e: Exception) {
                mainHandler.post {
                    dialog.dismiss()
                    Toast.makeText(this, s("تعذر تنزيل التحديث", "Could not download the update"), Toast.LENGTH_LONG).show()
                    try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://github.com/FZA3HA/skyV-android/releases/latest"))) } catch (_: Exception) {}
                }
            }
        }.start()
    }

    private fun openApkInstaller(apk: java.io.File) {
        try {
            if (Build.VERSION.SDK_INT >= 26 && !packageManager.canRequestPackageInstalls()) {
                val settings = Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + packageName))
                startActivity(settings)
                Toast.makeText(this, s("فعّل «التثبيت من مصادر غير معروفة» وبعدين ارجع للتحديث", "Allow installs from unknown sources, then retry the update"), Toast.LENGTH_LONG).show()
                return
            }
            val uri = androidx.core.content.FileProvider.getUriForFile(this, "com.fza3ha.skyv.provider", apk)
            val intent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(intent)
        } catch (_: Exception) {
            Toast.makeText(this, s("تعذر فتح مثبّت التحديث", "Could not open the installer"), Toast.LENGTH_LONG).show()
        }
    }

    companion object { private const val REQ_PICK = 42 }
}
