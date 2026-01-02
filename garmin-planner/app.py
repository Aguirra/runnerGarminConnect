import os
import sys
import threading
import tempfile
import traceback
import datetime
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import yaml

from treinos.generate_yaml_from_planilha import generate
from treinos.rules_manager import (
    load_rules,
    save_rules,
    load_default_rules,
    reset_user_rules,
    get_user_rules_path,
)
from planner.main import run_yaml, scheduleWorkouts
from planner.client import Client
from planner.parser import parseYaml




def resource_path(relative_path: str) -> Path:
    """
    Resolve caminhos tanto em modo normal (python app.py)
    quanto quando empacotado pelo PyInstaller (--onefile).
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return (base / relative_path).resolve()



def run_in_thread(fn, on_done):
    def _wrapped():
        try:
            result = fn()
            on_done(None, result)
        except Exception as e:
            on_done(e, None)

    t = threading.Thread(target=_wrapped, daemon=True)
    t.start()


class GarminCorridaApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Run Planner Pro")
        self.geometry("860x560")
        self.minsize(820, 520)

        # Vars
        self.xlsx_path = tk.StringVar()
        self.email = tk.StringVar(value=os.getenv("GARMIN_EMAIL", ""))
        self.password = tk.StringVar(value=os.getenv("GARMIN_PASSWORD", ""))
        self.save_session = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Selecione uma planilha, gere o YAML e/ou envie para o Garmin.")
        self.last_yaml_path: Path | None = None

        # Rules (loaded from %APPDATA%\GarminCorrida\rules.yaml with fallback)
        self.rules_data = load_rules()
        self._rules_vars: dict[str, tk.Variable] = {}

        # UI
        self._style()
        self._build()

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure("Title.TLabel", font=("Segoe UI", 14, "bold"))
        style.configure("Subtitle.TLabel", font=("Segoe UI", 10))
        style.configure("TButton", padding=(10, 6))
        style.configure("Danger.TButton", padding=(10, 6))

    def _build(self):
        # Header
        header = ttk.Frame(self, padding=(14, 12))
        header.pack(fill="x")

        ttk.Label(header, text="Garmin Corrida", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text="Gera YAML a partir da planilha e envia/agenda treinos no Garmin Connect.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        # Main
        main = ttk.Frame(self, padding=(14, 10))
        main.pack(fill="both", expand=True)

        main.columnconfigure(0, weight=1)

        # Form
        form = ttk.Labelframe(main, text="Configuração", padding=(12, 10))
        form.grid(row=0, column=0, sticky="nwe")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Planilha (.xlsx):").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=6)
        xentry = ttk.Entry(form, textvariable=self.xlsx_path)
        xentry.grid(row=0, column=1, sticky="we", pady=6)
        ttk.Button(form, text="Procurar…", command=self.pick_file).grid(row=0, column=2, padx=(8, 0), pady=6)

        ttk.Label(form, text="Email Garmin:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=6)
        ttk.Entry(form, textvariable=self.email).grid(row=1, column=1, columnspan=2, sticky="we", pady=6)

        ttk.Label(form, text="Senha Garmin:").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=6)
        ttk.Entry(form, textvariable=self.password, show="*").grid(row=2, column=1, columnspan=2, sticky="we", pady=6)

        ttk.Checkbutton(
            form,
            text="Salvar sessão localmente (.garth) — evita login toda vez",
            variable=self.save_session,
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(2, 8))

        # Buttons
        btns = ttk.Frame(form)
        btns.grid(row=4, column=0, columnspan=3, sticky="we", pady=(2, 0))
        btns.columnconfigure(0, weight=1)

        ttk.Button(btns, text="🧪 Gerar YAML (dry-run)", command=self.on_dry_run).grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(btns, text="💾 Salvar YAML como…", command=self.on_save_yaml_as).grid(row=0, column=1, sticky="w", padx=(0, 8))
        ttk.Button(btns, text="🚀 Enviar + Agendar", command=self.on_run).grid(row=0, column=2, sticky="w", padx=(0, 8))
        ttk.Button(btns, text="📅 Só agendar", command=self.on_schedule_only).grid(row=0, column=3, sticky="w")

        # Notebook (Preview / Logs)
        nb = ttk.Notebook(main)
        nb.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        main.rowconfigure(1, weight=1)

        self.preview = ScrolledText(nb, height=18, wrap="none", font=("Consolas", 10))
        self.preview.configure(state="disabled")
        nb.add(self.preview, text="Preview YAML")

        self.logs = ScrolledText(nb, height=12, wrap="word", font=("Consolas", 10))
        self.logs.configure(state="disabled")
        nb.add(self.logs, text="Logs")

       # Rules tab (com rolagem)
        self.rules_tab = ttk.Frame(nb)
        nb.add(self.rules_tab, text="Regras")

        scroll = ScrollableFrame(self.rules_tab)
        scroll.pack(fill="both", expand=True)

        # Tudo que antes ia em self.rules_tab, agora vai em scroll.content
        scroll.content.configure(padding=(12, 10))
        self._build_rules_tab(scroll.content)

        # Status bar
        status_bar = ttk.Frame(self, padding=(14, 8))
        status_bar.pack(fill="x")
        ttk.Label(status_bar, textvariable=self.status).pack(anchor="w")

    # -------- rules UI --------
    def _build_rules_tab(self, parent: ttk.Frame):
        parent.columnconfigure(0, weight=1)

        info = ttk.Frame(parent)
        info.grid(row=0, column=0, sticky="we")
        info.columnconfigure(0, weight=1)

        self.rules_hint = tk.StringVar()
        ttk.Label(
            info,
            textvariable=self.rules_hint,
            style="Subtitle.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=0, column=0, sticky="w", pady=(0, 8))

        # Vars (string-based to simplify validation)
        def v(name: str, initial: str = ""):
            var = tk.StringVar(value=initial)
            self._rules_vars[name] = var
            return var

        strides_box = ttk.Labelframe(parent, text="Strides", padding=(12, 10))
        strides_box.grid(row=1, column=0, sticky="we", pady=(0, 10))
        strides_box.columnconfigure(1, weight=1)

        ttk.Label(strides_box, text="Keywords (separadas por vírgula):").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(strides_box, textvariable=v("strides.keywords")).grid(row=0, column=1, sticky="we", pady=4)

        row2 = ttk.Frame(strides_box)
        row2.grid(row=1, column=0, columnspan=2, sticky="we", pady=4)
        for i in range(6):
            row2.columnconfigure(i, weight=1)

        ttk.Label(row2, text="Reps:").grid(row=0, column=0, sticky="w")
        ttk.Entry(row2, textvariable=v("strides.default_reps"), width=6).grid(row=0, column=1, sticky="w", padx=(4, 18))
        ttk.Label(row2, text="Dist (m):").grid(row=0, column=2, sticky="w")
        ttk.Entry(row2, textvariable=v("strides.default_dist_m"), width=8).grid(row=0, column=3, sticky="w", padx=(4, 18))
        ttk.Label(row2, text="Recovery:").grid(row=0, column=4, sticky="w")
        ttk.Entry(row2, textvariable=v("strides.default_recovery"), width=10).grid(row=0, column=5, sticky="w", padx=(4, 0))

        prog_box = ttk.Labelframe(parent, text="Progressivo", padding=(12, 10))
        prog_box.grid(row=2, column=0, sticky="we", pady=(0, 10))
        prog_box.columnconfigure(1, weight=1)

        ttk.Label(prog_box, text="Keywords (vírgula):").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(prog_box, textvariable=v("progressivo.keywords")).grid(row=0, column=1, sticky="we", pady=4)

        ttk.Label(prog_box, text="Split % (ex: 60,30,10):").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(prog_box, textvariable=v("progressivo.split_pct")).grid(row=1, column=1, sticky="we", pady=4)

        rowp = ttk.Frame(prog_box)
        rowp.grid(row=2, column=0, columnspan=2, sticky="we", pady=4)
        ttk.Label(rowp, text="Warmup:").grid(row=0, column=0, sticky="w")
        ttk.Entry(rowp, textvariable=v("progressivo.warmup"), width=10).grid(row=0, column=1, sticky="w", padx=(4, 18))
        ttk.Label(rowp, text="Cooldown:").grid(row=0, column=2, sticky="w")
        ttk.Entry(rowp, textvariable=v("progressivo.cooldown"), width=10).grid(row=0, column=3, sticky="w", padx=(4, 0))

        fart_box = ttk.Labelframe(parent, text="Fartlek", padding=(12, 10))
        fart_box.grid(row=3, column=0, sticky="we", pady=(0, 10))
        fart_box.columnconfigure(1, weight=1)

        ttk.Label(fart_box, text="Keywords (vírgula):").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(fart_box, textvariable=v("fartlek.keywords")).grid(row=0, column=1, sticky="we", pady=4)

        rowf = ttk.Frame(fart_box)
        rowf.grid(row=1, column=0, columnspan=2, sticky="we", pady=4)
        ttk.Label(rowf, text="Reps:").grid(row=0, column=0, sticky="w")
        ttk.Entry(rowf, textvariable=v("fartlek.default_reps"), width=6).grid(row=0, column=1, sticky="w", padx=(4, 18))
        ttk.Label(rowf, text="On:").grid(row=0, column=2, sticky="w")
        ttk.Entry(rowf, textvariable=v("fartlek.default_on"), width=10).grid(row=0, column=3, sticky="w", padx=(4, 18))
        ttk.Label(rowf, text="Off:").grid(row=0, column=4, sticky="w")
        ttk.Entry(rowf, textvariable=v("fartlek.default_off"), width=10).grid(row=0, column=5, sticky="w", padx=(4, 0))

        rowf2 = ttk.Frame(fart_box)
        rowf2.grid(row=2, column=0, columnspan=2, sticky="we", pady=4)
        ttk.Label(rowf2, text="Warmup:").grid(row=0, column=0, sticky="w")
        ttk.Entry(rowf2, textvariable=v("fartlek.warmup"), width=10).grid(row=0, column=1, sticky="w", padx=(4, 18))
        ttk.Label(rowf2, text="Cooldown:").grid(row=0, column=2, sticky="w")
        ttk.Entry(rowf2, textvariable=v("fartlek.cooldown"), width=10).grid(row=0, column=3, sticky="w", padx=(4, 0))

        # Buttons
        actions = ttk.Frame(parent)
        actions.grid(row=4, column=0, sticky="we")
        ttk.Button(actions, text="💾 Salvar", command=self.on_save_rules).grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(actions, text="♻️ Restaurar padrão", command=self.on_restore_default_rules).grid(row=0, column=1, sticky="w", padx=(0, 8))
        ttk.Button(actions, text="📤 Exportar", command=self.on_export_rules).grid(row=0, column=2, sticky="w", padx=(0, 8))
        ttk.Button(actions, text="📥 Importar", command=self.on_import_rules).grid(row=0, column=3, sticky="w")

        # Load current rules into the UI
        self._rules_to_vars(self.rules_data)
        self._refresh_rules_hint()

    def _refresh_rules_hint(self):
        user_path = get_user_rules_path()
        if user_path.exists():
            self.rules_hint.set(f"Regras personalizadas ativas: {user_path}")
        else:
            self.rules_hint.set(
                "Usando regras padrão embutidas. Clique em 'Salvar' para criar um rules.yaml em %APPDATA%\\GarminCorrida."
            )

    def _rules_to_vars(self, rules: dict):
        def join_kw(val):
            if isinstance(val, list):
                return ", ".join(map(str, val))
            return str(val or "")

        s = rules.get("strides", {})
        p = rules.get("progressivo", {})
        f = rules.get("fartlek", {})

        self._rules_vars["strides.keywords"].set(join_kw(s.get("keywords", [])))
        self._rules_vars["strides.default_reps"].set(str(s.get("default_reps", 4)))
        self._rules_vars["strides.default_dist_m"].set(str(s.get("default_dist_m", 100)))
        self._rules_vars["strides.default_recovery"].set(str(s.get("default_recovery", "60sec")))

        self._rules_vars["progressivo.keywords"].set(join_kw(p.get("keywords", [])))
        sp = p.get("split_pct", [60, 30, 10])
        self._rules_vars["progressivo.split_pct"].set(",".join(map(str, sp)) if isinstance(sp, list) else str(sp))
        self._rules_vars["progressivo.warmup"].set(str(p.get("warmup", "lap")))
        self._rules_vars["progressivo.cooldown"].set(str(p.get("cooldown", "lap")))

        self._rules_vars["fartlek.keywords"].set(join_kw(f.get("keywords", [])))
        self._rules_vars["fartlek.default_reps"].set(str(f.get("default_reps", 10)))
        self._rules_vars["fartlek.default_on"].set(str(f.get("default_on", "60sec")))
        self._rules_vars["fartlek.default_off"].set(str(f.get("default_off", "60sec")))
        self._rules_vars["fartlek.warmup"].set(str(f.get("warmup", "10min")))
        self._rules_vars["fartlek.cooldown"].set(str(f.get("cooldown", "10min")))

    def _vars_to_rules(self) -> dict:
        def split_keywords(s: str) -> list[str]:
            return [k.strip() for k in (s or "").split(",") if k.strip()]

        def parse_int(name: str, default: int) -> int:
            raw = self._rules_vars[name].get().strip()
            if not raw:
                return default
            return int(raw)

        def parse_split_pct(raw: str) -> list[int]:
            parts = [p.strip() for p in (raw or "").split(",") if p.strip()]
            vals = [int(x) for x in parts]
            if not vals:
                raise ValueError("Split % vazio.")
            if sum(vals) != 100:
                raise ValueError("Split % precisa somar 100 (ex: 60,30,10).")
            return vals

        rules = load_default_rules()

        rules["strides"] = {
            "keywords": split_keywords(self._rules_vars["strides.keywords"].get()),
            "default_reps": parse_int("strides.default_reps", 4),
            "default_dist_m": parse_int("strides.default_dist_m", 100),
            "default_recovery": self._rules_vars["strides.default_recovery"].get().strip() or "60sec",
        }

        rules["progressivo"] = {
            "keywords": split_keywords(self._rules_vars["progressivo.keywords"].get()),
            "split_pct": parse_split_pct(self._rules_vars["progressivo.split_pct"].get()),
            "warmup": self._rules_vars["progressivo.warmup"].get().strip() or "lap",
            "cooldown": self._rules_vars["progressivo.cooldown"].get().strip() or "lap",
        }

        rules["fartlek"] = {
            "keywords": split_keywords(self._rules_vars["fartlek.keywords"].get()),
            "default_reps": parse_int("fartlek.default_reps", 10),
            "default_on": self._rules_vars["fartlek.default_on"].get().strip() or "60sec",
            "default_off": self._rules_vars["fartlek.default_off"].get().strip() or "60sec",
            "warmup": self._rules_vars["fartlek.warmup"].get().strip() or "10min",
            "cooldown": self._rules_vars["fartlek.cooldown"].get().strip() or "10min",
        }

        return rules

    def on_save_rules(self):
        try:
            rules = self._vars_to_rules()
            p = save_rules(rules)
            self.rules_data = load_rules()
            self._refresh_rules_hint()
            self._append_log(f"💾 Regras salvas em: {p}")
            messagebox.showinfo("OK", "Regras salvas com sucesso!")
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao salvar regras: {e}")

    def on_restore_default_rules(self):
        if messagebox.askyesno("Confirmar", "Restaurar regras padrão? Isso remove suas regras personalizadas."):
            reset_user_rules()
            self.rules_data = load_rules()
            self._rules_to_vars(self.rules_data)
            self._refresh_rules_hint()
            self._append_log("♻️ Regras restauradas para o padrão.")

    def on_export_rules(self):
        try:
            rules = self._vars_to_rules()
            path = filedialog.asksaveasfilename(
                title="Exportar regras",
                defaultextension=".yaml",
                filetypes=[("YAML", "*.yaml"), ("Todos", "*.*")],
            )
            if not path:
                return
            Path(path).write_text(yaml.safe_dump(rules, sort_keys=False, allow_unicode=True), encoding="utf-8")
            self._append_log(f"📤 Regras exportadas para: {path}")
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao exportar regras: {e}")

    def on_import_rules(self):
        try:
            path = filedialog.askopenfilename(
                title="Importar regras",
                filetypes=[("YAML", "*.yaml"), ("Todos", "*.*")],
            )
            if not path:
                return
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict):
                raise ValueError("Arquivo inválido: esperado YAML com dicionário.")
            p = save_rules(data)
            self.rules_data = load_rules()
            self._rules_to_vars(self.rules_data)
            self._refresh_rules_hint()
            self._append_log(f"📥 Regras importadas e salvas em: {p}")
            messagebox.showinfo("OK", "Regras importadas com sucesso!")
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao importar regras: {e}")

    # -------- helpers --------
    def _append_log(self, text: str):
        self.logs.configure(state="normal")
        self.logs.insert("end", text.rstrip() + "\n")
        self.logs.see("end")
        self.logs.configure(state="disabled")

    def _set_preview(self, text: str):
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.preview.see("1.0")
        self.preview.configure(state="disabled")

    def pick_file(self):
        path = filedialog.askopenfilename(
            title="Selecione a planilha",
            filetypes=[("Excel", "*.xlsx"), ("Todos", "*.*")]
        )
        if path:
            self.xlsx_path.set(path)
            self.status.set("Planilha selecionada. Você pode gerar o YAML (dry-run) para conferir.")
            self._append_log(f"📄 Planilha: {path}")

    def _validate_xlsx(self) -> Path | None:
        p = self.xlsx_path.get().strip()
        if not p:
            messagebox.showwarning("Atenção", "Selecione uma planilha primeiro.")
            return None
        path = Path(p)
        if not path.exists():
            messagebox.showwarning("Atenção", "Planilha não encontrada.")
            return None
        return path

    def _validate_creds(self) -> tuple[str, str] | None:
        email = self.email.get().strip()
        pwd = self.password.get().strip()
        if not email or not pwd:
            messagebox.showwarning("Atenção", "Informe seu email e senha do Garmin.")
            return None
        return email, pwd

    def _generate_yaml_to(self, out_path: Path) -> Path:
        xlsx = self._validate_xlsx()
        if not xlsx:
            raise ValueError("Planilha não selecionada.")
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        generate(xlsx, out_path)
        self.last_yaml_path = out_path
        return out_path

    def _load_yaml_text(self, path: Path) -> str:
        return Path(path).read_text(encoding="utf-8")

    # -------- actions --------
    def on_dry_run(self):
        def job():
            self.status.set("Gerando YAML (dry-run)…")
            tmp = Path(tempfile.gettempdir()) / "garmin_corrida_preview.yaml"
            out = self._generate_yaml_to(tmp)
            return self._load_yaml_text(out)

        def done(err, yaml_text):
            if err:
                self._append_log("❌ Falha ao gerar YAML:\n" + traceback.format_exc())
                self.status.set("Falha ao gerar YAML.")
                messagebox.showerror("Erro", f"Falha ao gerar YAML:\n{err}")
                return
            self._set_preview(yaml_text)
            self._append_log(f"✅ YAML gerado (dry-run): {self.last_yaml_path}")
            self.status.set("YAML gerado (dry-run). Confira no Preview YAML.")

        run_in_thread(job, done)

    def on_save_yaml_as(self):
        # gera (se necessário) e salva em local escolhido
        def job():
            xlsx = self._validate_xlsx()
            if not xlsx:
                raise ValueError("Planilha não selecionada.")
            save_to = filedialog.asksaveasfilename(
                title="Salvar YAML",
                defaultextension=".yaml",
                filetypes=[("YAML", "*.yaml"), ("Todos", "*.*")]
            )
            if not save_to:
                return None  # cancelado
            out = self._generate_yaml_to(Path(save_to))
            return self._load_yaml_text(out)

        def done(err, yaml_text):
            if err:
                self._append_log("❌ Falha ao salvar YAML:\n" + traceback.format_exc())
                self.status.set("Falha ao salvar YAML.")
                messagebox.showerror("Erro", f"Falha ao salvar YAML:\n{err}")
                return
            if yaml_text is None:
                self._append_log("ℹ️ Salvamento cancelado.")
                self.status.set("Operação cancelada.")
                return
            self._set_preview(yaml_text)
            self._append_log(f"💾 YAML salvo em: {self.last_yaml_path}")
            self.status.set("YAML salvo.")

        # asksaveasfilename precisa rodar no thread principal
        # então fazemos sem thread para a escolha do caminho, e só geração em thread
        # mas para manter simples, rodamos tudo no main thread com try/except
        try:
            job_result = job()
            done(None, job_result)
        except Exception as e:
            done(e, None)

    def on_run(self):
        creds = self._validate_creds()
        if not creds:
            return
        email, pwd = creds

        def job():
            self.status.set("Gerando YAML e enviando ao Garmin…")
            # sempre gera um yaml temporário (ou reaproveita o último)
            if self.last_yaml_path and self.last_yaml_path.exists():
                yaml_path = self.last_yaml_path
            else:
                yaml_path = Path(tempfile.gettempdir()) / "garmin_corrida_run.yaml"
                self._generate_yaml_to(yaml_path)

            # preview
            self._set_preview(self._load_yaml_text(yaml_path))

            run_yaml(str(yaml_path), email=email, password=pwd, save_session=self.save_session.get())
            return str(yaml_path)

        def done(err, yaml_path):
            if err:
                self._append_log("❌ Falha no envio/agenda:\n" + traceback.format_exc())
                self.status.set("Falha no envio/agenda.")
                messagebox.showerror("Erro", f"Falha no envio/agenda:\n{err}")
                return
            self._append_log(f"✅ Concluído! YAML usado: {yaml_path}")
            self.status.set("Concluído! Verifique treinos e calendário no Garmin Connect.")
            messagebox.showinfo("OK", "Concluído! Verifique seus treinos e calendário no Garmin Connect.")

        self._append_log("🚀 Enviar + Agendar iniciado…")
        run_in_thread(job, done)

    def on_schedule_only(self):
        creds = self._validate_creds()
        if not creds:
            return
        email, pwd = creds

        def job():
            self.status.set("Preparando agendamento…")
            # garante YAML (gera se não existir)
            if self.last_yaml_path and self.last_yaml_path.exists():
                yaml_path = self.last_yaml_path
            else:
                yaml_path = Path(tempfile.gettempdir()) / "garmin_corrida_schedule.yaml"
                self._generate_yaml_to(yaml_path)

            self._set_preview(self._load_yaml_text(yaml_path))

            data = parseYaml(str(yaml_path))
            if not data or "schedulePlan" not in data:
                raise ValueError("Seu YAML não tem 'schedulePlan'. Nada para agendar.")

            schedulePlan = data["schedulePlan"]
            startDate = schedulePlan.get("start_from")
            if isinstance(startDate, str):
                startDate = datetime.date.fromisoformat(startDate)
            elif isinstance(startDate, datetime.datetime):
                startDate = startDate.date()
            if not isinstance(startDate, datetime.date):
                raise ValueError(f"start_from inválido: {startDate}")

            workouts = schedulePlan.get("workouts", [])
            conn = Client(email, pwd, save_session=self.save_session.get())
            scheduleWorkouts(startDate, workouts, conn)
            return str(yaml_path)

        def done(err, yaml_path):
            if err:
                self._append_log("❌ Falha ao agendar:\n" + traceback.format_exc())
                self.status.set("Falha ao agendar.")
                messagebox.showerror("Erro", f"Falha ao agendar:\n{err}")
                return
            self._append_log(f"📅 Agendamento concluído! YAML usado: {yaml_path}")
            self.status.set("Agendamento concluído! Verifique o calendário no Garmin Connect.")
            messagebox.showinfo("OK", "Agendamento concluído! Verifique o calendário no Garmin Connect.")

        self._append_log("📅 Só agendar iniciado…")
        run_in_thread(job, done)



class ScrollableFrame(ttk.Frame):
    """
    Frame com rolagem vertical (ttk), ideal pra colocar formulários longos.
    """
    def __init__(self, parent, *args, **kwargs):
        super().__init__(parent, *args, **kwargs)

        self.canvas = tk.Canvas(self, highlightthickness=0)
        self.vscroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vscroll.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vscroll.grid(row=0, column=1, sticky="ns")

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # Frame interno que vai receber os widgets
        self.content = ttk.Frame(self.canvas)
        self.window_id = self.canvas.create_window((0, 0), window=self.content, anchor="nw")

        # Ajusta a região de rolagem quando o conteúdo muda
        self.content.bind("<Configure>", self._on_content_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        # Scroll do mouse (Windows/macOS/Linux)
        self._bind_mousewheel(self.canvas)

    def _on_content_configure(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        # Faz o frame interno acompanhar a largura do canvas
        self.canvas.itemconfigure(self.window_id, width=event.width)

    def _bind_mousewheel(self, widget):
        # Windows / macOS
        widget.bind_all("<MouseWheel>", self._on_mousewheel)
        # Linux (algumas distros)
        widget.bind_all("<Button-4>", self._on_mousewheel_linux)
        widget.bind_all("<Button-5>", self._on_mousewheel_linux)

    def _on_mousewheel(self, event):
        # event.delta: Windows (120/-120), macOS (pequenos)
        if event.delta:
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_mousewheel_linux(self, event):
        if event.num == 4:
            self.canvas.yview_scroll(-1, "units")
        elif event.num == 5:
            self.canvas.yview_scroll(1, "units")


if __name__ == "__main__":
    GarminCorridaApp().mainloop()
