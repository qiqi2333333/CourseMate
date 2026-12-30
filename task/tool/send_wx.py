# Copyright (c) 2025 Mortal004
# All rights reserved.
# This software is provided for non-commercial use only.
# For more information, see the LICENSE file in the root directory of this project.

import logging
import traceback


def send_error(txt):
    """把错误追加写入 error.log（旧版 filemode='w' 会覆盖历史错误）。"""
    try:
        from datetime import datetime
        with open('error.log', 'a', encoding='utf-8', errors='replace') as f:
            f.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] {txt}\n")
    except Exception:
        pass


if __name__ == '__main__':
    try:
        你好
    except:
        error_msg = traceback.format_exc()
        send_error(error_msg)
