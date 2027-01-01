#!/usr/bin/env python3
"""End-to-end test of PDF files that other apps open (zakius/tennessine#71),
on the emulator or an attached device, with the browser installed there.

The test puts a PDF in Downloads and opens its content:// address as a file
manager does. Android must offer the browser for it, and the browser must show
the PDF's text in a tab. The PDF is deleted at the end. With APK, it first
installs that build over the installed one (an x86_64 build for the emulator:
./tennessine.py build x64).

Usage: tools/open_pdf_test.py [APK]
"""
import argparse
import re
import sys
import tempfile
from pathlib import Path

from screenshots import PACKAGE, adb, finish_setup, shell
from xpi_install_test import screen, wait_for

NAME = 'tennessine-open-pdf-test.pdf'
FILE = f'/sdcard/Download/{NAME}'
TEXT = 'Opened from another app'
DOWNLOADS = 'content://media/external/downloads'


def pdf():
    """A PDF of one page that says TEXT."""
    content = f'BT /F1 24 Tf 72 700 Td ({TEXT}) Tj ET'
    objects = ['<< /Type /Catalog /Pages 2 0 R >>',
               '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R'
               ' /Resources << /Font << /F1 5 0 R >> >> >>',
               f'<< /Length {len(content)} >>\nstream\n{content}\nendstream',
               '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    data, offsets = '%PDF-1.4\n', []
    for number, text in enumerate(objects, 1):
        offsets.append(len(data))
        data += f'{number} 0 obj\n{text}\nendobj\n'
    table = len(data)
    data += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'
    data += ''.join(f'{offset:010} 00000 n \n' for offset in offsets)
    return data + (f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n'
                   f'startxref\n{table}\n%%EOF\n')


def delete_pdf():
    shell(f"""content delete --uri {DOWNLOADS} --where "_display_name='{NAME}'" """)
    shell(f'rm -f {FILE}')


def add_pdf():
    """Puts the PDF in Downloads; returns its content:// address."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, NAME)
        path.write_text(pdf())
        adb('push', str(path), FILE)
    shell(f'content call --uri content://media --method scan_file --arg {FILE}')

    def found():
        rows = shell(f'content query --uri {DOWNLOADS} --projection _id'
                     f""" --where "_display_name='{NAME}'" """)
        return re.search(r'_id=(\d+)', rows)
    return f'{DOWNLOADS}/{wait_for(found, 30, "the PDF in MediaStore")[1]}'


def offered(address):
    """Whether Android offers the browser for the PDF."""
    return PACKAGE in shell('cmd package query-activities --brief -a android.intent.action.VIEW'
                            f' -t application/pdf -d {address}')


def run():
    address = add_pdf()
    # The browser turns its PDF activity on a while after it has started.
    shell(f'am start -a android.intent.action.VIEW -d about:blank {PACKAGE}')
    wait_for(lambda: offered(address), 60, 'Android to offer the browser for a PDF')
    # As the shell user: Android lets root grant no access to a file.
    shell('su shell am start -a android.intent.action.VIEW -t application/pdf'
          f' -d {address} --grant-read-uri-permission {PACKAGE}')
    wait_for(lambda: TEXT in screen(), 30, "the PDF's text on screen")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('apk', nargs='?')
    args = parser.parse_args()
    if args.apk:
        adb('install', '-r', args.apk)
    adb('root')
    adb('wait-for-device', timeout=30)
    shell(f'am force-stop {PACKAGE}')
    finish_setup()
    failure = None
    try:
        run()
    except AssertionError as error:
        failure = error
    finally:
        delete_pdf()
        shell(f'am force-stop {PACKAGE}')
    print(f'FAIL: {failure}' if failure else 'all passed')
    sys.exit(1 if failure else 0)


if __name__ == '__main__':
    main()
