package app.etra;

import android.graphics.Bitmap;

interface FrameSource {
    interface Listener {
        void frame(Bitmap bitmap);
        void failed(String reason);
        void revoked();
    }
    void request(int w,int h,int dpi);
    void detach();
    boolean reading();
    void close();
}
