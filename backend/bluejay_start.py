"""Single-port development entry point for a private Bluejay installation."""

import os
from pathlib import Path

import uvicorn


def setup_password():
    from staffdeck_harness.distribution.bootstrap import valid_initial_password
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("Bluejay · 首次启动")
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=24)
    panel.pack()
    ttk.Label(
        panel, text="设置管理员 admin 的初始密码", font=("Microsoft YaHei UI", 13, "bold")
    ).pack(anchor="w")
    ttk.Label(panel, text="至少 12 个字符，包含 8 种不同字符，首尾不能有空格。").pack(
        anchor="w", pady=(8, 12)
    )
    fields = []
    for label in ("新密码", "再次输入密码"):
        ttk.Label(panel, text=label).pack(anchor="w")
        field = ttk.Entry(panel, show="*", width=44)
        field.pack(fill="x", pady=(4, 10))
        fields.append(field)
    error = ttk.Label(panel, foreground="#b42318")
    error.pack(anchor="w", pady=(0, 10))
    result = None

    def submit(event=None):
        nonlocal result
        password = fields[0].get()
        if not valid_initial_password(password):
            error.configure(text="请按上方要求设置密码。")
            fields[0].focus_set()
        elif password != fields[1].get():
            error.configure(text="两次密码不一致，请重新确认。")
            fields[1].delete(0, "end")
            fields[1].focus_set()
        else:
            result = password
            window.destroy()

    ttk.Button(panel, text="确认并启动 Bluejay", command=submit).pack(fill="x")
    fields[0].bind("<Return>", lambda event: fields[1].focus_set())
    fields[1].bind("<Return>", submit)
    window.eval("tk::PlaceWindow . center")
    window.attributes("-topmost", True)
    window.after(500, lambda: window.attributes("-topmost", False))
    fields[0].focus_force()
    window.mainloop()
    if result is None:
        raise SystemExit("已取消设置。再次运行启动脚本即可重试。")
    return result


def main():
    if os.getenv("BLUEJAY_CONTAINER") == "1":
        root = Path(__file__).resolve().parent.parent
        os.environ["STAFFDECK_DISTRIBUTION_MANIFEST"] = str(root / "distribution/manifest.json")
        os.environ["STAFFDECK_INSTALL_ROOT"] = str(root)
        os.environ["STAFFDECK_HEADLESS"] = "true"
    password = os.environ.pop("BLUEJAY_INITIAL_ADMIN_PASSWORD", "")
    if password:
        os.environ["STAFFDECK_INITIAL_ADMIN_PASSWORD"] = password
    data = Path(os.environ.get("ULTRARAG_DATA_DIR") or Path.home() / ".bluejay-v2").resolve()
    data.mkdir(parents=True, exist_ok=True)
    os.environ["ULTRARAG_DATA_DIR"] = str(data)
    for key, folder in (
        ("BLUEJAY_SKILLS", "official"),
        ("BLUEJAY_WORKSPACE_ROOT", "workspaces"),
        ("BLUEJAY_EXPORT_ROOT", "deliveries"),
    ):
        if not os.environ.get(key):
            location = data / folder
            location.mkdir(exist_ok=True)
            os.environ[key] = str(location)
        if not Path(os.environ[key]).is_dir():
            raise SystemExit(f"{key} must be an existing mount")
    roots = [
        Path(os.environ[k]).resolve()
        for k in ("BLUEJAY_SKILLS", "BLUEJAY_WORKSPACE_ROOT", "BLUEJAY_EXPORT_ROOT")
    ]
    if any(a.is_relative_to(b) for i, a in enumerate(roots) for j, b in enumerate(roots) if i != j):
        raise SystemExit("Skill, workspace and delivery roots must be separate")
    from staffdeck_harness.distribution.bootstrap import configure_environment

    configure_environment()
    from app.db.database import engine
    from app.db.models import User
    from sqlalchemy import inspect
    from sqlmodel import Session, select

    with Session(engine) as db:
        installed = inspect(engine).has_table("users") and db.exec(select(User.id).limit(1)).first()
    if not installed and not os.getenv("STAFFDECK_INITIAL_ADMIN_PASSWORD"):
        if os.getenv("STAFFDECK_HEADLESS") == "true":
            raise SystemExit("Set BLUEJAY_INITIAL_ADMIN_PASSWORD (12+ characters) for first startup")
        print("请在 Bluejay 弹窗中设置 admin 密码，输入时会显示星号。", flush=True)
        os.environ["STAFFDECK_INITIAL_ADMIN_PASSWORD"] = setup_password()
    from single_port_app import app

    uvicorn.run(
        app,
        host=os.getenv("BLUEJAY_BIND", "127.0.0.1"),
        port=int(os.getenv("BLUEJAY_PORT", "8787")),
    )


if __name__ == "__main__":
    main()
