# 🏃‍♂️ RunPlannerPro

**RunPlannerPro** é um aplicativo desktop para gerar treinos de corrida a partir de uma planilha Excel, criar arquivos YAML compatíveis com o Garmin Connect e enviar/agendar automaticamente os treinos.

---

## ✨ Funcionalidades

- 📄 Geração de YAML a partir de planilha `.xlsx`
- 🧪 Modo *dry-run* com preview do YAML
- 🚀 Envio e agendamento automático no Garmin
- 📅 Opção “Só agendar” (sem recriar treinos)
- 🧠 Regras configuráveis via interface (Strides, Progressivo, Fartlek)
- 💾 Persistência automática de regras no AppData

---

## 🖥️ Requisitos

### Executável
- Windows 10+
- Não precisa ter Python instalado

### Desenvolvimento
- Python 3.11+ (recomendado 3.12)

---

## 📊 Planilha

- Aba preferencial: **Plano de Corrida**
- Caso não exista, a primeira aba será usada automaticamente

Colunas esperadas:
- Semana
- Data
- Dia
- Treino
- Detalhe

---

## 🧠 Regras

Configuráveis pela aba **Regras** no app.

As regras são salvas em:
```
%APPDATA%\GarminCorrida\rules.yaml
```

---

## 📘 Manual de Uso

1. Abrir o aplicativo
2. Selecionar a planilha
3. (Opcional) Ajustar regras
4. Gerar YAML (dry-run)
5. Enviar + Agendar ou Só agendar

---

## 🛠️ Gerar Executável

```powershell
pyinstaller --noconsole --onefile --name GarminCorrida ^
  --add-data "treinos\rules_default.yaml;treinos" app.py
```

---

Bons treinos! 🏃‍♂️
