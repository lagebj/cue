package local.cue.display;

import android.app.admin.DeviceAdminReceiver;

/**
 * The device administration receiver Android requires for Device Owner status. It intentionally does nothing: it holds no
 * logic, receives no commands and exposes no interface; all policy decisions are made in the app's own screens after local
 * authorisation (Maintenance).
 */
public class DeviceAdmin extends DeviceAdminReceiver {
}
