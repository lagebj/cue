package local.cue.display;

import java.io.File;
import java.util.Random;

/**
 * Feeds a byte stream captured from the Python adapter into the Android receiver in random read sizes and prints the
 * headline after every applied event (tests/test_android.py compares them). Time advances 10 ms per read.
 */
public final class StreamCheck {
    public static void main(String[] args) throws Exception {
        byte[] stream = TestMain.read(new File(args[0]));
        Random random = new Random(Long.parseLong(args[1]));
        Receiver rx = new Receiver(0);
        int gen = rx.connect();
        long now = 0;
        for (int i = 0; i < stream.length; ) {
            int n = Math.min(1 + random.nextInt(args.length > 2 ? Integer.parseInt(args[2]) : 300), stream.length - i);
            byte[] chunk = new byte[n];
            System.arraycopy(stream, i, chunk, 0, n);
            i += n;
            now += 10;
            if (rx.onBytes(gen, chunk, n, now)) {
                StatusLink.View v = rx.view();
                System.out.println(v.assessment.headline + "|" + v.link);
            }
        }
        System.out.println("errors=" + rx.framingErrors + " unsupported=" + rx.unsupportedFrames + " ignored=" + rx.ignoredNotices);
    }
}
