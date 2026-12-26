package app.etra;

import android.content.*;
import android.graphics.*;
import android.net.Uri;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.io.InputStream;
import java.util.concurrent.CancellationException;

public final class ScanActivity extends Base {
    private Uri uri;
    private Preview preview;
    private TextView tip,whole,back,next;
    private volatile int scanId;
    private List<Ocr.Line> lines=Collections.emptyList();
    private int chosen=-1;
    private Bitmap image;
    private boolean scanning;

    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        getWindow().setStatusBarColor(NAVY);getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        Intent intent=getIntent();
        uri=intent.getData();
        if(Intent.ACTION_SEND.equals(intent.getAction())){
            Object stream=intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if(stream instanceof Uri)uri=(Uri)stream;
            else if(intent.getClipData()!=null && intent.getClipData().getItemCount()>0)
                uri=intent.getClipData().getItemAt(0).getUri();
        }
        if(uri==null || !"content".equals(uri.getScheme())){toast("请从相册分享或选择一张截图");finish();return;}
        LinearLayout root=box(false);root.setBackgroundColor(NAVY);
        LinearLayout top=add(root,box(true));pad(top,9,3);
        add(top,icon("返回",R.drawable.back,WHITE,NAVY,this::finish),dp(46),dp(46),0);
        add(top,label("截图翻译",18,WHITE,true),0,WRAP,1).setGravity(Gravity.CENTER);
        whole=add(top,button("整图",0,WHITE,NAVY,this::all),WRAP,WRAP,0);
        preview=add(root,new Preview(),FULL,0,1);
        tip=add(root,label("正在读取图片…",13,0xffd4e3ff,false));tip.setGravity(Gravity.CENTER);pad(tip,6,9);
        LinearLayout card=add(root,box(false));panel(card);
        LinearLayout controls=add(card,box(true));
        back=add(controls,button("重新选区",0,BLUE,LIGHT,()->scan(null)),WRAP,dp(42),0);
        add(controls,new View(this),0,1,1);
        next=add(controls,button("下一行",R.drawable.arrow,BLUE,WHITE,()->select((chosen+1)%lines.size())),WRAP,dp(42),0);
        space(card,6);
        int height=getResources().getConfiguration().screenHeightDp;
        setupResult(card,Math.max(65,Math.min(158,(height-280)/3)));
        setContentView(root);
        scan(null);
    }
    private Bitmap load() throws Exception {
        if(Build.VERSION.SDK_INT>=28){
            return ImageDecoder.decodeBitmap(ImageDecoder.createSource(getContentResolver(),uri),(decoder,info,src)->{
                int w=info.getSize().getWidth(),h=info.getSize().getHeight();
                float scale=Math.min(1f,2304f/Math.max(w,h));
                decoder.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
                decoder.setTargetSize(Math.max(1,Math.round(w*scale)),Math.max(1,Math.round(h*scale)));
            });
        }
        BitmapFactory.Options o=new BitmapFactory.Options();o.inJustDecodeBounds=true;
        try(InputStream s=getContentResolver().openInputStream(uri)){BitmapFactory.decodeStream(s,null,o);}
        o.inJustDecodeBounds=false;o.inSampleSize=1;
        while(Math.max(o.outWidth,o.outHeight)/o.inSampleSize>2304)o.inSampleSize*=2;
        try(InputStream s=getContentResolver().openInputStream(uri)){return BitmapFactory.decodeStream(s,null,o);}
    }
    private void scan(Rect region){
        int seq=++scanId;generation++;
        scanning=true;enable(false);whole.setEnabled(false);next.setEnabled(false);back.setEnabled(false);
        chosen=-1;lines=Collections.emptyList();preview.invalidate();
        source.setText("");badge.setText("英文识别  ·  本机离线");meaning.setTextSize(16);meaning.setText("正在识别图片中的英文…");
        tip.setText("识别后可以点选文字，也可以拖动框选");
        Engine.queue.execute(()->{
            try{
                if(scanId!=seq)return;
                Bitmap img=image==null?load():image;
                if(img==null)throw new IllegalArgumentException();
                runOnUiThread(()->{if(seq==scanId){image=img;preview.invalidate();}});
                Rect part=region==null?new Rect(0,0,img.getWidth(),img.getHeight()):region;
                int w=part.width(),h=part.height();
                int[] pixels=new int[w*h];img.getPixels(pixels,0,w,part.left,part.top,w,h);
                List<Ocr.Line> result=Engine.recognize(pixels,w,h,()->seq!=scanId);
                for(Ocr.Line b:result){b.l+=part.left;b.r+=part.left;b.t+=part.top;b.b+=part.top;}
                runOnUiThread(()->{
                    if(seq!=scanId)return;
                    scanning=false;lines=result;preview.invalidate();
                    whole.setEnabled(!lines.isEmpty());next.setEnabled(lines.size()>1);back.setEnabled(true);
                    back.setText(region==null?"重新识别":"恢复整图");
                    if(lines.isEmpty()){
                        tip.setText("拖动框选英文区域，重新识别");
                        meaning.setText("没有找到清晰的英文，请框选局部或换一张图片。");
                    }else if(region!=null)all();
                    else {
                        int best=0;
                        for(int i=0;i<lines.size();i++){
                            if(lines.get(i).text.matches(".*[A-Za-z]{3,}.*")){best=i;break;}
                        }
                        select(best);
                    }
                });
            }catch(CancellationException ignored){}
            catch(Exception | LinkageError | OutOfMemoryError e){
                android.util.Log.e("etra","ocr "+e.getClass().getSimpleName());
                runOnUiThread(()->{if(seq==scanId){
                    scanning=false;
                    tip.setText("请尝试相册中保存的清晰截图");
                    meaning.setText("无法读取或识别图片。请从相册重新分享，或在首页选择截图。");
                    back.setEnabled(true);
                }});
            }finally{Engine.idle();}
        });
    }
    private void all(){
        chosen=-1;preview.invalidate();
        tip.setText("已选择 "+lines.size()+" 行   ·   轻点单行或拖动框选");
        translate(Ocr.join(lines));
    }
    private void select(int index){
        chosen=index;preview.invalidate();
        tip.setText((index+1)+" / "+lines.size()+"   ·   轻点文字或拖动框选");
        translate(lines.get(index).text);
    }
    @Override protected void onDestroy(){scanId++;super.onDestroy();}

    final class Preview extends View {
        private final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.FILTER_BITMAP_FLAG);
        private final RectF bounds=new RectF();
        float sx,sy,x,y,ratio;
        boolean dragging;
        Preview(){super(ScanActivity.this);setContentDescription("截图预览，点按文字或拖动选取区域");}
        @Override protected void onDraw(Canvas canvas){
            if(image==null)return;
            int w=getWidth(),h=getHeight();ratio=Math.min(w/(float)image.getWidth(),h/(float)image.getHeight());
            float l=(w-image.getWidth()*ratio)/2,t=(h-image.getHeight()*ratio)/2;
            bounds.set(l,t,w-l,h-t);p.setColor(WHITE);p.setStyle(Paint.Style.FILL);
            canvas.drawBitmap(image,null,bounds,p);
            for(int i=0;i<lines.size();i++){
                Ocr.Line b=lines.get(i);
                boolean selected=chosen==i||chosen==-1;
                RectF q=new RectF(l+b.l*ratio,t+b.t*ratio,l+b.r*ratio,t+b.b*ratio);
                p.setStyle(Paint.Style.FILL);p.setColor(selected?0x442557ff:0x112557ff);
                canvas.drawRoundRect(q,dp(3),dp(3),p);
                p.setStyle(Paint.Style.STROKE);p.setColor(selected?BLUE:0x885477dc);
                p.setStrokeWidth(selected?dp(2):dp(1));canvas.drawRoundRect(q,dp(3),dp(3),p);
            }
            if(dragging){
                RectF rect=new RectF(sx,sy,x,y);rect.sort();p.setStyle(Paint.Style.FILL);
                p.setColor(0x4427c4bc);canvas.drawRect(rect,p);
                p.setStyle(Paint.Style.STROKE);p.setColor(0xff00a695);p.setStrokeWidth(dp(2));canvas.drawRect(rect,p);
            }
        }
        @Override public boolean onTouchEvent(MotionEvent event){
            if(scanning||image==null||ratio<=0)return false;
            x=Math.max(bounds.left,Math.min(bounds.right,event.getX()));y=Math.max(bounds.top,Math.min(bounds.bottom,event.getY()));
            switch(event.getActionMasked()){
                case MotionEvent.ACTION_DOWN:sx=x;sy=y;dragging=false;return true;
                case MotionEvent.ACTION_MOVE:dragging=Math.abs(x-sx)>dp(8)||Math.abs(y-sy)>dp(8);invalidate();break;
                case MotionEvent.ACTION_CANCEL:dragging=false;invalidate();break;
                case MotionEvent.ACTION_UP:
                    dragging=false;invalidate();
                    if(Math.abs(x-sx)>dp(12)&&Math.abs(y-sy)>dp(8)){
                        Rect r=new Rect((int)((sx-bounds.left)/ratio),(int)((sy-bounds.top)/ratio),
                                (int)((x-bounds.left)/ratio),(int)((y-bounds.top)/ratio));
                        r.sort();
                        if(r.intersect(0,0,image.getWidth(),image.getHeight())&&r.width()>=6&&r.height()>=6)scan(r);
                    }else{
                        double best=dp(25)/ratio;int idx=-1;
                        float px=(x-bounds.left)/ratio,py=(y-bounds.top)/ratio;
                        for(int i=0;i<lines.size();i++){
                            Ocr.Line b=lines.get(i);
                            double distance=Math.hypot(Math.max(0,Math.max(b.l-px,px-b.r)),py-b.mid());
                            if(distance<best){best=distance;idx=i;}
                        }
                        if(idx>=0)select(idx);
                    }
            }
            return true;
        }
    }
}
