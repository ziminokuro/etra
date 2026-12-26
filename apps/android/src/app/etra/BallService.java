package app.etra;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.media.projection.*;
import android.os.*;
import android.provider.Settings;
import android.widget.Toast;

/** Standard mode. Its lifetime never exceeds the user's projection grant. */
public final class BallService extends Service {
    static final String GRANT="projection";
    private static final String CHANNEL="floating-translation";
    private BallController controller;
    @Override public IBinder onBind(Intent i){return null;}
    private Notification notification(){
        NotificationChannel channel=new NotificationChannel(CHANNEL,"悬浮球翻译",NotificationManager.IMPORTANCE_LOW);
        channel.setShowBadge(false);
        getSystemService(NotificationManager.class).createNotificationChannel(channel);
        PendingIntent stop=PendingIntent.getService(this,0,
                new Intent(this,BallService.class).setAction("STOP"),PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this,CHANNEL)
                .setSmallIcon(R.drawable.ball).setContentTitle("etra 悬浮球已开启")
                .setContentText("单击框选，双击翻译剪贴板，长按菜单。")
                .setOngoing(true).setOnlyAlertOnce(true)
                .addAction(new Notification.Action.Builder(null,"结束共享",stop).build()).build();
    }

    @Override public int onStartCommand(Intent command,int flags,int startId){
        if(command==null||"STOP".equals(command.getAction())){end();return START_NOT_STICKY;}
        if(controller!=null)return START_NOT_STICKY;
        Intent token=command.getParcelableExtra(GRANT);
        if(token==null||!Settings.canDrawOverlays(this)){end();return START_NOT_STICKY;}
        try{
            if(Build.VERSION.SDK_INT>=29)
                startForeground(12,notification(),ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
            else startForeground(12,notification());
            MediaProjection projection=getSystemService(MediaProjectionManager.class)
                    .getMediaProjection(Activity.RESULT_OK,token);
            command.removeExtra(GRANT);
            if(projection==null)throw new IllegalStateException();

            controller=new BallController(this,false,this::end);
            controller.start(new ScreenSource(projection,new Handler(Looper.getMainLooper()),controller));
        }catch(RuntimeException e){
            Toast.makeText(this,"无法开启悬浮球，请检查显示权限并重新授权",Toast.LENGTH_SHORT).show();
            end();
        }
        return START_NOT_STICKY;
    }
    private void end(){
        if(controller!=null)controller.destroy();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }
    @Override public void onConfigurationChanged(Configuration c){
        super.onConfigurationChanged(c);
        if(controller!=null)controller.rotate();
    }
    @Override protected void dump(java.io.FileDescriptor fd,java.io.PrintWriter out,String[] args){
        if(controller!=null)controller.dump(out);
    }
    @Override public void onDestroy(){
        if(controller!=null)controller.destroy();
        super.onDestroy();
    }
}
