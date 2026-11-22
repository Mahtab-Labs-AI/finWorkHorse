# Security policy

finWorkHorse stores account histories, broker tokens and AI keys, so security reports get priority.

## Reporting a vulnerability

Please **do not open a public issue**. Report it privately through GitHub: on this repository's **Security** tab, choose **Report a vulnerability**.

Include what you found, how to reproduce it and what an attacker could do with it. You will get an acknowledgement within 3 business days and a status update at least every 7 days until it is resolved.

## Scope

In scope: this repository's code, the official Docker images, and the hosted service once it exists.

Out of scope: social engineering, denial-of-service testing, and issues in third-party services (brokers, Massive, identity providers) unless our integration makes them worse.

## Design commitments

- The app and its MCP server are read-only toward brokers: they never place, change or cancel orders.
- Broker tokens and AI keys are encrypted per user, never logged and never returned to the browser.
- Each user's data is isolated with PostgreSQL row-level security.

## Supported versions

Before v1, only the latest release receives security fixes.
