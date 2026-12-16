# TalentAI – Event-Driven Talent Extraction Pipeline
**Complete Project Documentation, AWS Architecture & Deployment Guide**

---

## 1. Project Overview & Problem Statement

### Project Overview
**TalentAI** is a web-based, event-driven talent intelligence application that automatically parses uploaded resumes, extracts structured candidate profiles, and computes dynamic multi-dimensional talent scores in real time.

- **Web & API Layer (`app.py` + `templates/`):** Built with **Python Flask**, HTML5, CSS3, and vanilla JavaScript (with all CSS/JS embedded cleanly inside `templates/`).
- **Multi-Format Extraction:** Accepts `.pdf`, `.docx`, and `.txt` resumes using **PyPDF2** (`PdfReader`), **python-docx** (`Document` paragraphs + tables), and UTF-8/Latin-1 decoding.
- **Regex NLP Engine:** Identifies candidate **name**, **email**, **phone number**, and **technical skills** matched against a standardized **24-skill vocabulary**.
- **Multi-Dimensional Scoring Model:** Evaluates each resume on **Impact (30%)**, **Brevity (20%)**, **Style (25%)**, and **Soft Skills (25%)** to compute a transparent **Overall Talent Score (0–100)**.
- **Role-Based Access Control (RBAC):**
  - **HR Admin (`admin`):** Full pipeline visibility across all uploaded candidates, analytics, event logs, and **CSV report export** (`/export/csv`).
  - **Standard User (`user`):** Manages and inspects **only their own** uploaded resumes; blocked (`403 Forbidden`) from viewing other users' records or exporting global CSV reports.
- **AWS Cloud Integration (Boto3):** Integrates **Amazon DynamoDB**, **Amazon SNS**, **AWS IAM**, and **Amazon EC2** (Gunicorn + Nginx) with an automatic local JSON fallback for offline development and classroom testing.

### Problem Statement
HR and recruiting teams receive hundreds of resumes per job opening across inconsistent PDF, Word, and plain-text layouts. Manual intake creates slow bottlenecks, inconsistent scoring criteria, and privacy risks when candidate records are shared across teams without access controls. TalentAI solves this by automating extraction, standardizing multi-dimensional candidate scoring, enforcing strict RBAC isolation, emitting real-time AWS SNS alerts, and providing HR admins with one-click CSV exports.

---

## 2. Folder Structure

```text
TalentAI_Project/
├── app.py                      # Complete Flask backend, NLP engine, scoring model & AWS Boto3 integration
├── requirements.txt            # Python dependencies (Flask, PyPDF2, python-docx, boto3, gunicorn)
├── .env.example                # Environment variables template for AWS & Flask configuration
├── PROJECT_DOCUMENTATION.md    # Complete architecture, DynamoDB, IAM, SNS & EC2 documentation
├── README.md                   # Quickstart guide
└── templates/                  # All frontend HTML files (with embedded CSS & JS; no static/ folder)
    ├── base.html
    ├── login.html
    ├── register.html
    ├── dashboard.html
    ├── upload.html
    ├── candidate_detail.html
    ├── architecture.html
    └── error.html
```

---

## 3. Objective 1: Components of the Talent Extraction Pipeline

| Component | Technology | Role in TalentAI |
| :--- | :--- | :--- |
| **Web Server & Routing** | Flask (`app.py`) | Handles authentication, RBAC decorators (`@login_required`, `@admin_required`), file uploads, REST JSON/HTML responses, CSV streaming, and `/health` probes. |
| **PDF Extractor** | `PyPDF2` (`PdfReader`) | Iterates through all PDF pages and extracts text reliably from PDF resume streams. |
| **DOCX Extractor** | `python-docx` (`Document`) | Extracts text from both Word paragraphs and table cells (common in two-column resume templates). |
| **Plain-Text Extractor** | Python I/O (`utf-8` / `latin-1`) | Decodes `.txt` resumes cleanly with fallback encoding support. |
| **Regex NLP Engine** | Python `re` | Extracts Name, Email, Phone Number, and matches skills against the 24-skill vocabulary. |
| **Scoring Model** | Python Scoring Engine (`score_resume`) | Computes Impact, Brevity, Style, Soft Skills, Overall Score, Tier, and actionable improvement tips. |
| **Database Layer** | Amazon DynamoDB (`boto3`) | Stores `TalentAI_Users`, `TalentAI_Candidates`, and `TalentAI_ActivityLogs` with `Decimal` conversion. |
| **Event Notifications** | Amazon SNS (`boto3`) | Publishes structured JSON events on resume processing and high-score candidate alerts (`>= 75`). |
| **Access & Security** | AWS IAM + Flask Sessions + Werkzeug | Enforces least-privilege AWS permissions via IAM Instance Profile and RBAC via hashed passwords (`pbkdf2:sha256`). |
| **Production Hosting** | Amazon EC2 + Gunicorn + Nginx | Serves WSGI workers via Gunicorn behind an Nginx reverse proxy on Ubuntu Linux. |

### Cloud Cost Management & Architecture Principles
- **On-Demand Billing (`PAY_PER_REQUEST`)** on DynamoDB avoids paying for idle provisioned RCU/WCU capacity during low-traffic periods.
- **Stateless Compute & In-Memory Parsing:** Resume bytes are parsed in memory (`io.BytesIO`) without storing bulky temporary files on disk, keeping EBS volume costs minimal.
- **SNS Pay-Per-Publish:** Amazon SNS incurs near-zero cost for HR notification emails/webhooks compared to polling workers.

---

## 4. Objective 2: Event-Driven Resume Processing Flow

Every resume upload triggers a deterministic 6-stage event-driven pipeline inside `run_talent_extraction_pipeline()`:

```mermaid
flowchart LR
    U["User / HR Admin Browser"] -->|HTTPS / Nginx| G["Gunicorn + Flask (EC2)"]
    G -->|1. RESUME_UPLOADED| V["Validate Format & Size"]
    V -->|2. TEXT_EXTRACTED| E["PyPDF2 / python-docx / UTF-8"]
    E -->|3. NLP_PARSED| N["Regex NLP (Name, Email, Phone, 24 Skills)"]
    N -->|4. CANDIDATE_SCORED| S["Scoring Model (Impact, Brevity, Style, Soft Skills)"]
    S -->|5. RECORD_PERSISTED| D[("Amazon DynamoDB\nTalentAI_Candidates\nTalentAI_ActivityLogs")]
    S -->|6. SNS_NOTIFICATION_SENT| SNS["Amazon SNS Topic\nTalentAI-Pipeline-Events"]
    SNS -->|Email / Webhook Alert| HR["HR Team Subscribers"]
```

### AWS Global Infrastructure, Networking & Security
- **Region & Availability Zones:** Deploy inside a single AWS Region (e.g., `us-east-1`) using a VPC with public subnets for the EC2/Nginx ingress tier and security group rules allowing only ports `80/443` (HTTP/HTTPS) publicly and port `22` (SSH) restricted to your admin IP.
- **IAM Security Best Practices:** Attach an **IAM Role (Instance Profile)** directly to the EC2 instance rather than hardcoding `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` in source files.

---

## 5. Objective 3: Multi-Format Extraction & 24-Skill Regex NLP

### Supported File Formats
- **PDF (`.pdf`):** `PyPDF2.PdfReader(io.BytesIO(file_bytes))` iterates every page and joins non-empty page text.
- **Word (`.docx`):** `docx.Document(io.BytesIO(file_bytes))` extracts all paragraphs and table rows so multi-column Word resumes do not drop contact info or skills.
- **Plain Text (`.txt`):** Decoded as UTF-8 with Latin-1 fallback.

### 24-Skill Technical Vocabulary
| # | Canonical Skill | # | Canonical Skill | # | Canonical Skill |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `Python` | 9 | `CSS` | 17 | `Git` |
| 2 | `Java` | 10 | `React` | 18 | `Linux` |
| 3 | `JavaScript` | 11 | `Node.js` | 19 | `CI/CD` |
| 4 | `TypeScript` | 12 | `Flask` | 20 | `Machine Learning` |
| 5 | `C++` | 13 | `Django` | 21 | `Data Analysis` |
| 6 | `SQL` | 14 | `AWS` | 22 | `REST API` |
| 7 | `NoSQL` | 15 | `Docker` | 23 | `DynamoDB` |
| 8 | `HTML` | 16 | `Kubernetes` | 24 | `Terraform` |

Regex extraction also normalizes common aliases (e.g., `Postgres`/`MySQL` → `SQL`, `k8s` → `Kubernetes`, `Amazon Web Services` → `AWS`, `GitHub Actions`/`Jenkins` → `CI/CD`) back to the canonical 24-skill vocabulary.

---

## 6. Objective 4: Multi-Dimensional Scoring Model

Each resume receives four sub-scores on a **0–100** scale, combined into a weighted **Overall Talent Score**:

$$\text{Overall Score} = 0.30(\text{Impact}) + 0.20(\text{Brevity}) + 0.25(\text{Style}) + 0.25(\text{Soft Skills})$$

1. **Impact (30%):** Counts quantified achievements (`%`, `$`, `2x`, `10+ years/users`) plus strong action verbs (`architected`, `built`, `optimized`, `reduced`, `scaled`, `led`, etc.).
2. **Brevity (20%):** Rewards optimal length (250–750 words) and concise line lengths (4–16 words per line on average).
3. **Style (25%):** Checks standard resume sections (`Experience`, `Education`, `Skills`, `Summary/Projects`), complete contact information (Name + Email + Phone), and bullet-point formatting.
4. **Soft Skills (25%):** Detects collaboration, leadership, communication, mentoring, agility, ownership, adaptability, and problem-solving terms.

### Talent Tiers
- **80 – 100:** `Top Talent`
- **65 – 79.9:** `Strong Match`
- **45 – 64.9:** `Developing`
- **0 – 44.9:** `Needs Review`

---

## 7. Amazon DynamoDB Database Design & Manual Setup Instructions

TalentAI uses **3 dedicated Amazon DynamoDB tables** connected in `app.py` via `boto3.resource('dynamodb')`:

### Table Schema Summary

| Table Name | Partition Key (PK) | Key Type | Sort Key | Stored Attributes |
| :--- | :--- | :--- | :--- | :--- |
| **`TalentAI_Users`** | `user_id` | String (`S`) | None | `user_id`, `full_name`, `email`, `password_hash`, `role` (`admin` \| `user`), `created_at` |
| **`TalentAI_Candidates`** | `candidate_id` | String (`S`) | None | `candidate_id`, `uploaded_by`, `uploader_email`, `filename`, `file_type`, `candidate_name`, `candidate_email`, `candidate_phone`, `skills`, `skill_count`, `impact_score`, `brevity_score`, `style_score`, `soft_skills_score`, `overall_score`, `tier`, `word_count`, `raw_text_preview`, `processing_ms`, `status`, `created_at` |
| **`TalentAI_ActivityLogs`** | `log_id` | String (`S`) | None | `log_id`, `event_type`, `candidate_id`, `user_id`, `user_email`, `details`, `sns_message_id`, `timestamp` |

### Step-by-Step Instructions to Create Tables Manually in AWS Console

Repeat these steps for each of the three tables (`TalentAI_Users`, `TalentAI_Candidates`, `TalentAI_ActivityLogs`):

1. Sign in to the **AWS Management Console** and open **Amazon DynamoDB** (`Services` → `Database` → `DynamoDB`).
2. Confirm your AWS Region in the top-right bar matches `.env` (`AWS_REGION`, e.g., `us-east-1`).
3. Click **Create table**.
4. Enter the **Table name** and **Partition key**:
   - **Table 1:** Name = `TalentAI_Users` | Partition key = `user_id` | Type = **String**
   - **Table 2:** Name = `TalentAI_Candidates` | Partition key = `candidate_id` | Type = **String**
   - **Table 3:** Name = `TalentAI_ActivityLogs` | Partition key = `log_id` | Type = **String**
5. Leave **Sort key** empty.
6. Under **Table settings**, select **Customize settings** → **Capacity mode: On-demand** (recommended to stay cost-effective and free of capacity throttling).
7. Leave Encryption at rest as **Owned by Amazon DynamoDB** (default).
8. Click **Create table** and wait until all 3 tables show status **Active**.

---

## 8. Amazon SNS & AWS IAM Configuration

### Creating the Amazon SNS Topic (AWS Console)
1. Open **Amazon SNS** in AWS Console → **Topics** → **Create topic**.
2. Choose **Standard** type, Name: `TalentAI-Pipeline-Events`, Display name: `TalentAI`.
3. Click **Create topic** and copy the resulting **Topic ARN** (e.g., `arn:aws:sns:us-east-1:123456789012:TalentAI-Pipeline-Events`) into your `.env` file as `SNS_TOPIC_ARN`.
4. Open the topic → click **Create subscription** → Protocol: **Email** → Endpoint: your HR admin email address → confirm the subscription via the confirmation email sent by AWS.

### Least-Privilege AWS IAM Policy (for EC2 Instance Role)
Create an IAM Policy named `TalentAI-EC2-LeastPrivilegePolicy` and attach it to an EC2 IAM Role (`TalentAI-EC2-Role`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "TalentAIDynamoDBAccess",
      "Effect": "Allow",
      "Action": [
        "dynamodb:DescribeTable",
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:DeleteItem",
        "dynamodb:Scan",
        "dynamodb:Query"
      ],
      "Resource": [
        "arn:aws:dynamodb:us-east-1:*:table/TalentAI_Users",
        "arn:aws:dynamodb:us-east-1:*:table/TalentAI_Candidates",
        "arn:aws:dynamodb:us-east-1:*:table/TalentAI_ActivityLogs"
      ]
    },
    {
      "Sid": "TalentAISNSPublish",
      "Effect": "Allow",
      "Action": [
        "sns:Publish"
      ],
      "Resource": "arn:aws:sns:us-east-1:*:TalentAI-Pipeline-Events"
    }
  ]
}
```

---

## 9. Objective 5: Accuracy, Security & Performance Evaluation

| Evaluation Area | Verification Method | Expected Production Criterion |
| :--- | :--- | :--- |
| **Extraction Accuracy** | Test PDF, DOCX (with tables), and TXT resumes | Name, email, phone, and 24-skill vocabulary extracted accurately without crashes. |
| **Scoring Correctness** | Verify weighted formula `0.30*I + 0.20*B + 0.25*S + 0.25*SS` | High-impact resumes score `>= 75` and trigger `HIGH_SCORE_ALERT` SNS events; sparse resumes receive improvement tips. |
| **RBAC & Security** | Test Standard User vs. HR Admin on `/candidates/<id>`, `/export/csv`, and `/candidates/<id>/delete` | Standard Users receive `403 Forbidden` on other users' candidate IDs and `/export/csv`. Passwords stored with `werkzeug.security` hashes. |
| **Performance** | Measure `processing_ms` and `/health` latency | End-to-end extraction + NLP + scoring completes in `< 200 ms` for typical 1–3 page resumes. |

---

## 10. Objective 6: Amazon EC2 Deployment Guide (Gunicorn + Nginx)

1. **Launch EC2 Instance:**
   - AMI: **Ubuntu Server 22.04 LTS** or **24.04 LTS** (`t3.micro` or `t2.micro`).
   - Attach IAM Role: `TalentAI-EC2-Role`.
   - Security Group Inbound Rules: Port `22` (My IP), Port `80` (`0.0.0.0/0`), Port `443` (`0.0.0.0/0`).

2. **Install System Dependencies & Clone Project:**
   ```bash
   sudo apt update && sudo apt upgrade -y
   sudo apt install -y python3-pip python3-venv nginx git
   cd /opt
   sudo git clone <your-repo-url> talentai
   sudo chown -R ubuntu:ubuntu /opt/talentai
   cd /opt/talentai
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   # Edit .env with SECRET_KEY, AWS_MODE=aws, AWS_REGION, and SNS_TOPIC_ARN
   ```

3. **Create a `systemd` Service for Gunicorn (`/etc/systemd/system/talentai.service`):**
   ```ini
   [Unit]
   Description=Gunicorn instance to serve TalentAI Flask App
   After=network.target

   [Service]
   User=ubuntu
   Group=www-data
   WorkingDirectory=/opt/talentai
   Environment="PATH=/opt/talentai/venv/bin"
   EnvironmentFile=/opt/talentai/.env
   ExecStart=/opt/talentai/venv/bin/gunicorn --workers 3 --bind 127.0.0.1:8000 app:app
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```

   Enable and start Gunicorn:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl start talentai
   sudo systemctl enable talentai
   sudo systemctl status talentai
   ```

4. **Configure Nginx Reverse Proxy (`/etc/nginx/sites-available/talentai`):**
   ```nginx
   server {
       listen 80;
       server_name _;
       client_max_body_size 12M;

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
       }
   }
   ```

   Activate Nginx site and verify `/health`:
   ```bash
   sudo ln -s /etc/nginx/sites-available/talentai /etc/nginx/sites-enabled/
   sudo rm -f /etc/nginx/sites-enabled/default
   sudo nginx -t
   sudo systemctl restart nginx
   curl http://localhost/health
   ```
