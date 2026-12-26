package app.etra;

import app.etra.ICancel;
import android.graphics.Bitmap;
import android.hardware.HardwareBuffer;
import android.os.Bundle;

interface IInference {
    Bitmap snapshot(in HardwareBuffer source, int colorSpaceId);
    oneway void prepareOcr();
    Bundle recognize(in Bitmap region, ICancel cancel);
    String translate(String text, ICancel cancel);
}
