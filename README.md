# PricePulse — Multi-Site Product Price Tracker

A local Python + Flask + SQLite web app that monitors product prices across **Amazon**, **Flipkart**, **Bookswagon**, and any custom e-commerce site, tracks price history, and alerts you when prices drop or reach your goal price.

## Features

- **Multi-site price extraction**: Built-in extractors for Amazon, Flipkart, and Bookswagon, plus JSON-LD / OpenGraph / custom CSS or XPath selectors for other stores.
- **Background monitoring**: Automatically checks each active product on its configured interval (15 min to 24 hr).
- **Notifications**:
  - **Windows Desktop Toast Notifications** (native Windows 10/11 popup)
  - **Email Alerts (SMTP)** (supports Gmail App Passwords & custom SMTP)
  - **In-App Notification History & Unread Badges**
- **Interactive Dashboard**: Search, store/status filters, KPI summary cards, and inline SVG price history charts with goal-price threshold line.

## Quick Start

```powershell
python run.py
```

Then open [http://127.0.0.1:5055](http://127.0.0.1:5055) in your browser.
