# Lorem Ipsum Platform — design notes

> **Status:** draft · **Owner:** platform team · **Last review:** sprint 42

Lorem ipsum dolor sit amet, *consectetur adipiscing elit*. Sed do eiusmod tempor
incididunt ut labore et **dolore magna aliqua**. See the [migration plan](migration-plan.md)
for the rollout, and `config/settings.toml` for the defaults.

## Goals

1. Ut enim ad minim veniam, quis nostrud exercitation
2. Duis aute irure dolor in **reprehenderit** in voluptate
3. Excepteur sint occaecat cupidatat ~~non proident~~ proident

## Options compared

| Option | Latency | Cost / month | Notes |
|---|---|---|---|
| **A — single node** | 12 ms | € 40 | simplest, no failover |
| B — primary + replica | 15 ms | € 85 | *recommended* |
| C — managed cluster | 22 ms | € 310 | overkill for now |

## Example config

```toml
[server]
host = "127.0.0.1"
port = 7532
workers = 4
```

- Sunt in culpa qui officia deserunt mollit anim
  - id est laborum, sed ut perspiciatis
  - unde omnis iste natus error
- Nemo enim ipsam voluptatem quia voluptas

---

Neque porro quisquam est, qui dolorem ipsum quia dolor sit amet.
