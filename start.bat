@echo off
REM Vera Bot — Quick Start Script
REM Run from the magicpin-ai-challenge directory

echo === Step 1: Generate expanded dataset ===
cd dataset
python generate_dataset.py --out expanded
cd ..

echo.
echo === Step 2: Start Vera bot (in background) ===
echo Starting bot at http://localhost:8080
start "Vera Bot" cmd /k "cd vera_bot && uvicorn bot:app --host 0.0.0.0 --port 8080"

echo Waiting 5 seconds for bot to start...
timeout /t 5 /nobreak

echo.
echo === Step 3: Health check ===
curl http://localhost:8080/v1/healthz

echo.
echo === Step 4: Run judge simulator ===
python judge_simulator.py

echo.
echo === Bot is running! ===
echo To generate submission.jsonl, run: python generate_submission.py
echo To expose publicly via ngrok, run: ngrok http 8080
