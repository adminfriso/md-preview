# Migration plan

Lorem ipsum dolor sit amet: the cut-over runs in three phases. Diagrams are
plain `mermaid` code fences.

## Request flow

```mermaid
flowchart LR
    U[Client] -->|HTTPS| P(Proxy)
    P --> A[App v2]
    P -.->|fallback| L[App v1]
    A --> D[(Primary DB)]
    D -->|replication| R[(Replica)]
```

## Cut-over

```mermaid
sequenceDiagram
    participant Ops
    participant App
    participant DB
    Ops->>DB: snapshot + replicate
    DB-->>Ops: lag < 1 s
    Ops->>App: switch traffic
    App->>DB: writes
    App-->>Ops: health ok
```

## Timeline

```mermaid
gantt
    dateFormat  YYYY-MM-DD
    section Prepare
    Replica up        :a1, 2026-01-05, 5d
    Dry run           :a2, after a1, 3d
    section Switch
    Cut-over          :b1, after a2, 1d
    Clean-up          :b2, after b1, 4d
```
