package com.fza3ha.skyv

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

/** Keeps downloads running in the background with a foreground notification. */
class DownloadService : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        DownloadEngine.init(this)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "skyV downloads", NotificationManager.IMPORTANCE_LOW)
        )
        startFg(buildNotification("skyV"))
        DownloadEngine.addListener { task ->
            if (task.state == TaskState.RUNNING || task.state == TaskState.QUEUED) {
                nm.notify(1, buildNotification(progressText(task)))
            } else if (DownloadEngine.runningCount() == 0 && DownloadEngine.waitingCount() == 0) {
                stopForeground(STOP_FOREGROUND_REMOVE)
                nm.cancel(1)
                stopSelf()
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startFg(buildNotification("skyV"))
        return START_STICKY
    }

    private fun startFg(n: Notification) {
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(1, n)
        }
    }

    private fun progressText(t: TaskItem): String {
        val pct = (t.progress * 100).toInt()
        return "${t.title} — $pct%"
    }

    private fun buildNotification(text: String): Notification =
        Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setContentTitle("skyV")
            .setContentText(text)
            .setOngoing(true)
            .build()

    companion object { const val CHANNEL = "skyv_downloads" }
}
