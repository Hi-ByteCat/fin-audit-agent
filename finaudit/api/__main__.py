"""python -m finaudit.api [--host 127.0.0.1] [--port 18720]"""
import argparse

import uvicorn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")  # 只监听本机，通过 SSH 端口转发访问
    ap.add_argument("--port", type=int, default=18720)
    args = ap.parse_args()
    uvicorn.run("finaudit.api.app:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
