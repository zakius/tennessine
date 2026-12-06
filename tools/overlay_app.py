"""A test app that covers the screen with a half-transparent overlay, as a
screen dimmer does. Taps pass through it to the app below, which Android tells
that another app's window covers it (MotionEvent.FLAG_WINDOW_IS_OBSCURED): a
view that filters touches when obscured drops them. It builds with the JDK and
the Android SDK in the Chromium tree that ./tennessine.py build syncs."""
import os
import re
import subprocess
import zipfile
from pathlib import Path

from screenshots import adb, shell

PACKAGE = 'org.tennessine.overlaytest'
CHROMIUM = Path(__file__).resolve().parents[1] / 'work/build/tennessine/chromium/src'
JDK = CHROMIUM / 'third_party/jdk/current/bin'
SDK = CHROMIUM / 'third_party/android_sdk/public'

MANIFEST = f'''<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{PACKAGE}">
  <uses-permission android:name="android.permission.SYSTEM_ALERT_WINDOW"/>
  <application android:label="Overlay test">
    <activity android:name=".Overlay" android:exported="true"
        android:theme="@android:style/Theme.Translucent.NoTitleBar"/>
  </application>
</manifest>
'''

# The overlay lives on in the app's process after the activity finishes. At
# half opacity Android lets taps through: from Android 12, only an overlay at
# most 0.8 opaque does.
SOURCE = f'''package {PACKAGE};

import android.app.Activity;
import android.graphics.PixelFormat;
import android.os.Bundle;
import android.view.View;
import android.view.WindowManager;

public class Overlay extends Activity {{
    @Override
    protected void onCreate(Bundle state) {{
        super.onCreate(state);
        WindowManager.LayoutParams params = new WindowManager.LayoutParams(
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                        | WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
                PixelFormat.TRANSLUCENT);
        params.alpha = 0.5f;
        View dimmer = new View(getApplicationContext());
        dimmer.setBackgroundColor(0xff000000);
        getApplicationContext().getSystemService(WindowManager.class).addView(dimmer, params);
        finish();
    }}
}}
'''


def newest(paths):
    """The path of PATHS whose name has the highest version number."""
    return max(paths, key=lambda path: [int(n) for n in re.findall(r'\d+', path.name)])


def build(folder):
    """Builds the app in FOLDER; returns the APK's path."""
    env = {**os.environ, 'PATH': f'{JDK}:{os.environ["PATH"]}'}
    build_tools = newest(SDK.glob('build-tools/[0-9]*'))
    android_jar = newest(SDK.glob('platforms/android-[0-9]*')) / 'android.jar'

    def run(*args):
        result = subprocess.run([str(arg) for arg in args], capture_output=True, text=True,
                                env=env)
        if result.returncode:
            raise RuntimeError(f'{Path(args[0]).name} failed: {result.stdout}{result.stderr}')

    folder.mkdir()
    (folder / 'AndroidManifest.xml').write_text(MANIFEST)
    source = folder / 'src' / PACKAGE.replace('.', '/') / 'Overlay.java'
    source.parent.mkdir(parents=True)
    source.write_text(SOURCE)
    run(JDK / 'javac', '-source', '17', '-target', '17', '-nowarn', '-classpath', android_jar,
        '-d', folder / 'classes', source)
    run(build_tools / 'd8', '--min-api', '26', '--lib', android_jar, '--output', folder,
        *(folder / 'classes').rglob('*.class'))
    unsigned = folder / 'unsigned.apk'
    run(build_tools / 'aapt2', 'link', '--manifest', folder / 'AndroidManifest.xml',
        '-I', android_jar, '--min-sdk-version', '26', '--target-sdk-version', '35',
        '-o', unsigned)
    with zipfile.ZipFile(unsigned, 'a') as apk:
        apk.write(folder / 'classes.dex', 'classes.dex')
    aligned = folder / 'aligned.apk'
    run(build_tools / 'zipalign', '-p', '-f', '4', unsigned, aligned)
    keystore = folder / 'test.keystore'
    run(JDK / 'keytool', '-genkeypair', '-keystore', keystore, '-storepass', 'overlay',
        '-alias', 'overlay', '-keyalg', 'RSA', '-dname', 'CN=Overlay test', '-validity', '2')
    apk = folder / 'overlay.apk'
    run(build_tools / 'apksigner', 'sign', '--ks', keystore, '--ks-pass', 'pass:overlay',
        '--out', apk, aligned)
    return apk


def install(folder):
    """Builds the app in FOLDER and installs it, allowed to draw over other
    apps. Each build signs it with a new key, so a copy already installed goes
    first."""
    apk = build(folder)
    uninstall()
    adb('install', str(apk))
    shell(f'appops set {PACKAGE} SYSTEM_ALERT_WINDOW allow')


def show():
    shell(f'am start -W -n {PACKAGE}/.Overlay')


def hide():
    shell(f'am force-stop {PACKAGE}')


def uninstall():
    """Uninstalls the app, if it is installed."""
    shell(f'pm uninstall {PACKAGE} || true')
