# TalentAI – Event-Driven Talent Extraction Pipeline

A complete, beginner-friendly **Flask + AWS (DynamoDB, SNS, IAM, EC2)** web application that extracts text from **PDF, DOCX, and TXT** resumes, parses contact details and **24 technical skills** using regex NLP, scores candidates across **Impact, Brevity, Style, and Soft Skills**, enforces **Role-Based Access Control (HR Admin & Standard User)**, and supports **CSV export**.

## Quick Start (Local Development)

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Run the Flask server:
   ```bash
   python app.py
   ```
3. Open `http://localhost:5000` in your browser.
4. Sign in with the built-in demo accounts:
   - **HR Admin:** `admin@talentai.io` / `Admin@123` (Full pipeline dashboard, all candidates, CSV export)
   - **Standard User:** `recruiter@talentai.io` / `User@123` (Own resume uploads & scores only)

## Documentation
See [PROJECT_DOCUMENTATION.md](PROJECT_DOCUMENTATION.md) for the complete architecture, 24-skill vocabulary, scoring formulas, **Amazon DynamoDB manual console creation steps**, **IAM least-privilege policy**, **Amazon SNS setup**, and **Amazon EC2 (Gunicorn + Nginx)** deployment guide.
