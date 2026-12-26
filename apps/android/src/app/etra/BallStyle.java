package app.etra;

import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.drawable.GradientDrawable;
import android.widget.ImageView;

/** The preview and both overlay services share one appearance. */
final class BallStyle {
    static final int MIN_SIZE=36, MAX_SIZE=72, DEFAULT_SIZE=50;
    static final int MIN_OPACITY=25, MAX_OPACITY=100, DEFAULT_OPACITY=100;
    final int size,opacity;
    final boolean autoHide;

    BallStyle(Context c){
        SharedPreferences p=c.getSharedPreferences("ball",Context.MODE_PRIVATE);
        size=clamp(p.getInt("sizeDp",DEFAULT_SIZE),MIN_SIZE,MAX_SIZE);
        opacity=clamp(p.getInt("opacity",DEFAULT_OPACITY),MIN_OPACITY,MAX_OPACITY);
        autoHide=p.getBoolean("autoHide",true);
    }
    static void save(Context c,int size,int opacity,boolean autoHide){
        c.getSharedPreferences("ball",Context.MODE_PRIVATE).edit()
                .putInt("sizeDp",clamp(size,MIN_SIZE,MAX_SIZE))
                .putInt("opacity",clamp(opacity,MIN_OPACITY,MAX_OPACITY))
                .putBoolean("autoHide",autoHide).apply();
    }
    private static int clamp(int n,int low,int high){
        return Math.max(low,Math.min(high,n));
    }
    static void configure(ImageView icon,int sizeDp){
        float density=icon.getResources().getDisplayMetrics().density;
        int padding=Math.round(density*sizeDp*.14f);
        icon.setPadding(padding,padding,padding,padding);
        if(icon.getDrawable()==null)icon.setImageResource(R.drawable.etra);
        GradientDrawable disk=new GradientDrawable();
        disk.setShape(GradientDrawable.OVAL);
        disk.setColor(0xffffffff);
        disk.setStroke(Math.max(1,Math.round(density)),0xffafc7ff);
        icon.setBackground(disk);
    }
}
