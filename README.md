# DeviceBroker

DeviceBroker lets independently authenticated users lease CPU slices from
machines they do not administer. Anyone can install and operate a broker on
macOS or Linux. Each broker stores policy and lease state locally, and lenders
run approved jobs on their own machines.

| Role | Runs on | Responsibility |
|---|---|---|
| Broker | Your own macOS or Linux host | Authenticate peers over SSH, enforce resource grants, allocate slices transactionally, and serve the operator dashboard |
| Lender | Each machine contributing CPUs | Advertise CPU capacity, fetch assigned work, and confirm when the slices can be reused |
| Borrower | A client with OpenSSH | Request authorized slices, submit a built-in kernel, and fetch its result |

Requests can reserve one CPU slice, a named bundle, or a set of slices across
multiple lenders. A bundle is granted as one lease. Distinct borrowers can use
disjoint slices from the same lender at the same time. Linux lenders can pin
workers to their assigned logical CPUs. macOS lenders use logical reservations.

| I want to… | Start here |
|---|---|
| Install or try DeviceBroker | [Install with Python](#install-with-python) · [Open the operator console](#open-the-operator-console) |
| Operate a broker, lend CPUs, or submit work | [Install and run your own broker](#install-and-run-your-own-broker) |
| Understand how work and results move | [Deployment at a glance](#deployment-at-a-glance) · [Distributed execution](#distributed-execution) |
| See how leases are granted and released | [Lease lifecycle](#lease-lifecycle) · [Resource contention](#one-cpu-lender-independent-borrowers) |
| Publish the dashboard or inspect the build pipeline | [Host the live dashboard on the broker](#host-the-live-dashboard-on-the-broker) · [Hosted dashboard and CI/CD](#hosted-dashboard-and-cicd) |
| Review isolation, recovery, and limitations | [Isolation boundaries and permitted IPC](#isolation-boundaries-and-permitted-ipc) · [Retrying requests and handling failures](#retrying-requests-and-handling-failures) · [Scope and verification](#scope-and-verification) |

## Install with Python

Use Python 3.9 or newer. This command installs from the GitHub repository in an
isolated environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install 'devicebroker @ git+https://github.com/abhyudaymishr/DeviceBroker.git'
devicebroker --help
```

Building from GitHub or a source distribution requires a C++17 compiler and
SQLite development headers. On macOS, install the Xcode Command Line Tools.
On Debian or Ubuntu, install `build-essential` and `libsqlite3-dev`.
Install OpenSSH for remote lending and borrowing.

GitHub Actions builds a source distribution and a platform-specific wheel. To
install a downloaded wheel, run `python -m pip install /path/to/devicebroker-*.whl`.
The package is prepared for PyPI. The GitHub install works independently of a
PyPI upload.

From a source checkout, run `./Open-Console.command --demo` to try a two-lender
example locally, including the dashboard and the complete lease lifecycle.

## Deployment at a glance

```mermaid
flowchart TB
    Borrowers["Borrower machines"] -->|"SSH requests and result reads"| SSH
    Lenders["Lender machines"] -->|"SSH inventory, work polls and acknowledgements"| SSH
    Browser["Operator browser"] -->|"Private launch link and API session"| Console
    subgraph Host["Broker machine"]
        SSH["OpenSSH and restricted peer keys"] -->|"Fixed borrower or lender principal"| Gateway["C++ gateway and allocator"]
        Console["Python operator console"] -->|"Actions under configured actor"| Gateway
        Console -->|"Read-only inventory and lease snapshots"| Store[("Local SQLite journal")]
        Gateway <-->|"Transactional policy, allocations and results"| Store
    end
    Lenders -->|"Fork built-in kernels"| Workers["Lender workers and persistent lane files"]
```

The broker host owns the SQLite journal. Lenders pull work via the gateway and
run kernels on their own machines. The console reads broker metadata and submits
actions through the same gateway under its configured operator identity.

## Install and run your own broker

Install on each broker and lender host. From a source checkout, `make install`
offers a per-user installation without a virtual environment. Borrowers can
use `devicebroker request` or send the same commands with OpenSSH.

```sh
make install
export PATH="$HOME/.local/bin:$PATH"
```

The default installation is per user. Use `make install PREFIX=/absolute/path`
to install under a different prefix and add its `bin` directory to your PATH.
Run broker administration commands under the dedicated Unix account that owns
the broker database. The example below uses one broker account on a machine
with an OpenSSH server reachable by both borrowers and lenders. Cloudflare is
optional for publishing the operator dashboard.

```mermaid
flowchart TB
    Install["Install DeviceBroker"] --> Inventory["Broker operator defines inventory and grants"]
    Inventory --> Init["Initialize the broker database"]
    Install --> Keys["Each peer generates its own SSH key pair"]
    Keys --> Enroll["Broker operator enrolls each public key"]
    Init --> Enroll
    Enroll --> Restrict["Install restricted entries in authorized_keys"]
    Restrict --> Lender["Lender verifies host key and starts polling"]
    Restrict --> Borrower["Borrower verifies host key and submits a request"]
    Lender --> Ready["Broker admits eligible work against reported capacity"]
    Borrower --> Ready
```

### 1. Initialize the broker and enroll peers

On the broker, create an inventory for your own lenders and policies. This
example grants Alice and Bob independent access to both CPU pools. Use
`pinned` for Linux affinity enforcement or `logical` for macOS scheduling slots.

```sh
cat > inventory.conf <<'EOF'
autocpu east-cores east logical u.Alice,u.Bob
autocpu west-cores west logical u.Alice,u.Bob
EOF
devicebroker init inventory.conf
devicebroker console --actor Alice
```

The database defaults to `~/.local/state/devicebroker/broker.db` or uses
`$XDG_STATE_HOME/devicebroker/broker.db` when set. Pass `--db /absolute/path`
to `init`, `console`, and `enroll` to select another local database.
Initialization refuses to replace an existing database.

Each remote borrower and lender generates its own Ed25519 SSH key pair
with `ssh-keygen -t ed25519 -f ~/.ssh/devicebroker` and gives the broker operator
only its public key. Use a distinct key pair per principal. On the broker,
review the output of these commands, then add each entry to the dedicated broker
account's `~/.ssh/authorized_keys` once. Use the restricted entry exactly as
printed. OpenSSH forces the corresponding gateway identity for that key.

```sh
devicebroker enroll borrower Alice ./alice.pub
devicebroker enroll borrower Bob ./bob.pub
devicebroker enroll lender east ./east.pub
devicebroker enroll lender west ./west.pub
```

Enrollment binds authentication to a principal. The inventory controls which
resources that principal can access. Keep the operator console's private link
with the operator. Borrowers use their own SSH identities.

### 2. Connect lenders

On each peer, configure an SSH host alias with the broker hostname and Unix
account, the peer's own private key, and `IdentitiesOnly yes`. Verify the
broker's SSH host key before connecting. For example, East's
`~/.ssh/config` entry is:

```sshconfig
Host my-broker-east
    HostName broker.example.org
    User devicebroker
    IdentityFile ~/.ssh/devicebroker
    IdentitiesOnly yes
```

On East, run `devicebroker lend my-broker-east`. On West, use its own key
and alias, such as `devicebroker lend my-broker-west`. Each lender publishes
its available CPU slices and polls the broker for work. The lender keeps its lane
state under the installation user's state directory. Use `--lanes /absolute/path`
to specify a persistent lane directory explicitly.

### 3. Borrow and run a task

Set up Alice's SSH alias `my-broker-alice` using Alice's own private key.
From Alice's machine, request any available CPU slice from either pool by
selecting that pool. For a task spanning both pools, replace the selector with
an explicit comma-separated list of concrete slices shown in the operator's
inventory.

```sh
devicebroker request my-broker-alice submit req1 u.Alice dot-demo any@east-cores -
# Replace HANDLE with the third field of the active reply.
devicebroker request my-broker-alice dot HANDLE op1 1,2,3,4 5,6,7,8
# After the lender completes the job, seal and then read its published result.
devicebroker request my-broker-alice seal HANDLE
devicebroker request my-broker-alice result u.Alice dot-demo
```

The result is `70`. If the submission is queued, poll
`devicebroker request my-broker-alice status u.Alice dot-demo` for its handle.
If seal reports unfinished work, retry it after the lender has polled. If the
result is pending, retry it after the lender acknowledges release. Bob can
request another slice from the same lender independently. Each operator owns
their installation's database, SSH identities, inventory, and dashboard.

## Open the operator console

On macOS, double-click **Open-Console.command** in the extracted folder. From a terminal on macOS or Linux, run `make ui`. The launcher builds the C++17 broker and opens a browser on a private loopback session. It requires a C++17 compiler, Make, SQLite development headers and Python 3.8 or later. The web interface runs offline.

On the first visit, the dashboard opens a short walkthrough of the overview, inventory, lease request, and results. Use **Quick guide** to replay it.

The default session discovers the local machine's available logical CPUs and opens an empty, temporary broker. Choose **Request lease** and **One slice · local-cpus** to use it. The lender refreshes its inventory after each worker sweep and starts additional worker lanes as independent tasks become runnable. Linux workers bind to their assigned CPU. macOS workers use logical reservations.

For the separate guided example, run `./Open-Console.command --demo`. This example uses a disposable database and two local lender adapters. Alice and Bob each hold an independent East slice. A shared Lab task holds a two-lender bundle and another task is queued behind it. The sample slices are logical reservations. **DeviceBroker-Preview.html** opens a browsable snapshot without building the application.

1. Open **feature-extract** from the lease ledger. Choose **Run kernel**, keep the example vectors, then run the dot product.
2. Once all stages show **done**, choose **Seal lease**. The owner acknowledges the drain before the broker publishes the result.
3. Choose **Read result** to see 70. Inspect **east-compute** to see the released slice.
4. Choose **Request lease**, enter a unique task name and select a personal sponsor. **One slice** lets the broker choose an eligible slice. **Whole bundle** requests every slice together. The custom selector accepts a comma-separated list of exact slices and bundles.

To inspect an existing schema-v2 or schema-v3 broker and send supported borrower commands under a fixed local identity, run:

```sh
./Open-Console.command --db /path/to/broker.db --actor Alice
```

The operator can view inventory and lease metadata across the broker. Mutations and result reads go through the C++ gateway under the launch identity. The session link grants access to this trusted local operator view. Keep it private. For an existing database, run owner adapters in their usual deployment. Stop the console with Control-C. Stopping a temporary session discards its jobs.

## Host the live dashboard on the broker

```mermaid
flowchart TB
    Browser["Operator browser"] -->|"HTTPS using the private launch link"| Route{"Dashboard access route"}
    Route -->|"Direct HTTPS"| Proxy["Reverse proxy on the broker host"]
    Route -->|"Cloudflare HTTPS"| Edge["Worker serves the page"]
    Edge -->|"Authenticated API requests via VPC binding"| Tunnel["Private Cloudflare Tunnel"]
    Tunnel --> Connector["cloudflared on the broker host"]
    Proxy -->|"Preserve the public Host header"| Console["Operator console on loopback"]
    Connector --> Console
    Console -->|"Actions"| Gateway["C++ gateway"]
    Console -->|"Read-only snapshots"| DB[("Broker database")]
    Gateway <-->|"Lease state and results"| DB
```

The public browser route serves the operator console. Borrowers and lenders
continue to use their restricted SSH keys against the broker gateway. A running
console and, for the Cloudflare route, a connected tunnel are needed for live
inventory and lease actions.

On the broker machine, use the database that the lender adapters already poll.
Replace the example database path, actor and DNS name with your own. From the
DeviceBroker directory run:

```sh
./Open-Console.command --db /path/to/broker.db --actor Alice --public-origin https://broker.example.org
```

This starts a headless console on `127.0.0.1:8780` and prints a private HTTPS
launch link. For a single-machine trial, omit `--db` to start a temporary broker
with the machine’s CPU lender. For a durable deployment, keep `--db` and run
the configured lenders independently. Each operator link grants its holder the
configured actor’s commands and the broker-wide inventory view. Restarting the
console rotates the link. Protect its terminal output or service logs accordingly.

Point the hostname at the broker host and configure your HTTPS reverse proxy to
forward that hostname to the console, preserving the browser’s Host header. For
example, with Caddy installed on the broker and the hostname reachable on ports
80 and 443, run in a second terminal:

```sh
caddy reverse-proxy --from broker.example.org --to 127.0.0.1:8780
```

Open the full launch link on the operator machine, request a lease and run a
kernel. The lender pulls the work from the broker and reports the result into
the same database. Remote lenders use the SSH setup below. For an existing
HTTPS proxy or Cloudflare Tunnel, route its HTTPS hostname to the same loopback
port and use that hostname in `--public-origin`. Use the private launch link
for operator access. The public hostname alone opens the dashboard shell.

### Live dashboard on Cloudflare Workers

Build the public page from the live console template with
`python3 -B -c 'import sys; sys.path.insert(0,"console"); from server import page; print(page())' > /tmp/dashboard.html`.
Upload it as a text module named `dashboard.html` alongside the JavaScript module.
The page loads from Cloudflare and its private API calls go to the broker.

Deploy `deploy/live-worker.mjs` as a separate module Worker named
`devicebroker-live`. Create an HTTP VPC Service for `127.0.0.1:8780` through a
named Cloudflare Tunnel running on the broker machine. Bind that service to the
Worker as `BROKER` and enable its workers.dev route. Start the console with
`--public-origin https://devicebroker-live.<your-subdomain>.workers.dev` and
the existing broker database. Keep the console, tunnel and lender running.

The Worker forwards dashboard reads and lease actions to that one service.
The console validates the operator token and actor rights. A disconnected
tunnel gives a service-unavailable response. The dashboard polls for changes
while visible and refreshes after each action. The static-demo CI workflow
deploys to a separate Worker.

## Hosted dashboard and CI/CD

```mermaid
flowchart TB
    Ref["Pull request, main push or manual run"] --> Native["Native tests on Ubuntu and macOS"]
    Ref --> Web["Dashboard tests and web build"]
    Native --> Package["Build, check and install Python packages"]
    Package --> Artifacts["Upload source distribution and platform wheel"]
    Web --> Dashboard["Upload tested dashboard and version marker"]
    Artifacts --> Gate{"All checks passed on current main with deployment configured?"}
    Dashboard --> Gate
    Gate -->|"Yes"| Deploy["Deploy the tested demo to Cloudflare"]
    Deploy --> Verify["Verify the public version marker"]
    Gate -->|"No"| End["Finish checks without deployment"]
```

Run `make web` to build the interactive browser demo into `dist/`. Open
`dist/index.html` to request simulated slices, watch requests queue, and run a
sample kernel. Each tab starts with its own example data. For live leases,
open your broker's private operator link with a lender connected to that broker.

GitHub Actions runs the native tests on Ubuntu and macOS, tests the dashboard, and packages the tested web build on pushes to `main` and on pull requests. For production deployment, set the repository Actions variable `CLOUDFLARE_ACCOUNT_ID` and the `production` environment secret `CLOUDFLARE_API_TOKEN`. Use a token scoped to deploying this Worker. With the variable configured, a green `main` build publishes the checked artifact and verifies the public revision endpoint. Manual dispatch validates or redeploys the current main branch through the same checks.

Run `make test-web` to build and test the browser demo locally. It uses the C++ broker and sample inventory to generate its initial fixture. The static deployment contains the generated dashboard and its version marker.

## Build and run

From the extracted DeviceBroker directory on macOS or Linux, install a C++17 compiler, Make, and SQLite 3 development headers and library. The graphical console, demonstrations and integration suite use Python 3. The remote transport also uses OpenSSH.

```sh
make
make demo
make test
./borrow --help
```

The demonstration runs each gateway and worker invocation as a separate process with temporary state. It shows disjoint personal leases, a group revocation during a pending completion, a dependent task, and a distributed dot product. The reference checker is available as `./borrow check`.

### Try a job manually

Run this transcript in one shell from the project directory. The temporary directory holds an independent broker database and one private lane file per owner. The local gateway interface assumes a trusted operator who can select the identities below.

```sh
state=$(mktemp -d)
./borrow init "$state/lab.db" examples/lab.conf
alice() { printf '%s\n' "$*" | ./borrow gateway "$state/lab.db" user/Alice; }
east() { ./borrow owner-once "$state/east.lane" local "$state/lab.db" east; }
west() { ./borrow owner-once "$state/west.lane" local "$state/lab.db" west; }

lease=$(alice submit req1 g.Lab product @lab-pair - | awk '{print $3}')
alice dot "$lease" op1 1,2,3,4 5,6,7,8
east
west
alice seal "$lease"
east
west
alice result g.Lab product
```

Expected final line is `result 70`. East computes the first two products, giving 17. West receives that subtotal and contributes 53. After `seal`, both adapters poll once more to confirm quiescence. Only then can another job borrow the bundle or consume its published output. A single-process restart between these commands preserves the state.

### Distributed execution

```mermaid
sequenceDiagram
    participant A as Alice
    participant B as Broker and journal
    participant E as East lender
    participant W as West lender
    A->>B: Submit group task for the two-lender bundle
    B-->>A: Grant both slices and return one lease handle
    A->>B: Register dot product with the operation key
    E->>B: Poll with East lane ID
    B-->>E: Issue East ticket, first vector chunk and seed 0
    E->>B: Report first subtotal 17
    W->>B: Poll with West lane ID
    B-->>W: Issue West ticket, second vector chunk and seed 17
    W->>B: Report accumulated result 70
    A->>B: Seal the completed lease
    B-->>A: Closing, both slices still reserved
    E->>B: Poll and acknowledge East is drained
    W->>B: Poll and acknowledge West is drained
    Note over B: Publish 70 and release claims in the broker transaction
    A->>B: Request the task result
    B-->>A: Result 70
```

The second lender receives its assignment only after the first stage has
committed. Each lane and work ticket belongs to its authenticated lender.

## What crosses each boundary

| Boundary | Implementation |
|---|---|
| Borrower → gateway | A server-selected user principal and a fresh attempt handle. Each command consults current sponsor rights. A personal lease belongs to its user. Group members may share a handle. |
| Gateway → allocator | A single SQLite write transaction on the broker host orders admission, policy withdrawal, operation acceptance and fence updates. The broker returns a response after commit. |
| Allocator → owners | A grant charges every concrete atom and all its configured pools. Owners fetch work with separate authenticated owner principals. The first pull assigns a unique stage ticket to one lane. |
| Owner → worker | A forked process receives one built-in operation, a private temporary working directory, CPU/file/descriptor limits, a lane lock and a private result pipe. The owner waits for the worker to exit before acknowledging it. |
| Worker stage → next host | The gateway stores the stage result under the attempt and sequence number. Only the proper owner can pull the next stage's input. Cross-host stages exchange bounded values via the broker. |
| Closing → released | New work stops. Outstanding tickets can still report completion. Each owner acknowledges when it has zero running tickets for the attempt. All claims remain charged until the final acknowledgement. |
| Task → successor | A published scalar stays available to authorized readers after release. A child can name earlier tasks under its sponsor as predecessors. At execution it receives the sum of their published outputs modulo 1,000,000,007 as an additional initial accumulator. |

### Commands and rights

Borrower commands are one printable ASCII line followed by a newline. Errors give a nonzero process exit. Identifiers are case-sensitive. The second field of a status reply is the durable attempt number. Its third field, when present, is the opaque handle. The server keeps the handle as a tombstone after closure.

| Command | Required authority and result |
|---|---|
| `submit REQ SPONSOR TASK SELECTOR DEPS` | Submit right and policy grants on every atom. A comma-separated selector can include named bundles such as `@lab-pair`. Use `-` for no predecessors. Returns `queued` or `active`. |
| `status SPONSOR TASK` | Any right under the sponsor permits lookup of the latest attempt phase and handle. |
| `dot HANDLE KEY XS YS` | Execute right. Run one modular dot product over equal-length, comma-separated vectors. Inputs range from 0 to 1,000,000,006. Each stage receives a contiguous coordinate range. |
| `run HANDLE KEY SEED` | Execute right. Demonstration kernel folds each byte of the current atom name into the accumulator with `v = (33*v + byte) % 1000000007`. |
| `seal HANDLE` | Execute right. After all stages finish, request successful closure. Repeating it returns the recorded state. |
| `cancel HANDLE` / `withdraw SPONSOR TASK` | Cancel right. The first closes an active attempt. The second withdraws the currently queued attempt. |
| `result SPONSOR TASK` | Inspect right. Read the published scalar. |
| `borrow revoke DB g.Lab Bob` | Local broker administration. A membership removal closes all live leases of that group, suppresses publication during drain and rechecks pending submissions. Personal leases continue. |

The inventory grants group rights with letters `s` (submit), `e` (execute), `i` (inspect output/replay) and `c` (cancel). Personal identities have all four rights for themselves and still require a device permit. Use `permit` for each sponsor and concrete atom. Each atom consumes a positive charge on its primary pool. A `charge ATOM POOL UNITS` directive adds a positive charge on another pool. Declare pools and atoms before their uses. The example inventory is in `examples/lab.conf`.

### Lease lifecycle

```mermaid
stateDiagram-v2
    [*] --> Queued: Valid submission recorded
    Queued --> Active: Dependencies ready and all required claims granted
    Queued --> Cancelled: Withdrawn or submit right removed
    Active --> Closing: Sealed, cancelled, revoked or CPU unavailable
    Closing --> Published: Every lender drained and closure succeeded
    Closing --> Cancelled: Every lender drained and closure failed or was revoked
    Published --> [*]
    Cancelled --> [*]
```

A request can pass through `queued` and become `active` in its submission
transaction. While `closing`, its claims and pool charges stay reserved,
including during lender disconnects. The final successful drain publishes the
result and releases the claims. The journal retains the completed attempt for
retries and authorized reads.

### Dynamic CPU lenders

Use `autocpu POOL OWNER pinned|logical SPONSOR[,SPONSOR...]` once per dedicated lender. This declares its permitted personal and group sponsors. The lender supplies the number and identities of the available logical CPUs. The broker creates a slice and a unit of pool capacity for each reported CPU. Declare group members and their rights separately. The same lender, pool and slice-name prefix must be dedicated to this source.

For example, on a Linux lender with a local broker:

```sh
make
./borrow init east.db examples/dynamic-cpus.conf
python3 cpu_lender.py east-lanes local east.db east
```

Borrowers request `any@east-cores` for one permitted available CPU. That selector can draw from a pool larger than 64 CPUs. A single explicit multi-slice lease still admits at most 64 slices. A whole-bundle request snapshots the currently advertised slices. Each sponsor can have up to 128 unfinished attempts. The existing 8,192-byte gateway frame also bounds one CPU-ID report. The system measures logical processors; hardware threads on the same physical core can appear separately.

On a separate lender host, run `python3 cpu_lender.py east-lanes ssh borrow-east` using its fixed owner SSH alias. Keep one publisher and a persistent lane directory per lender. On Linux the publisher reads its process affinity mask, which can contain nonconsecutive CPU IDs. On macOS choose `logical` in the broker inventory. The lender reports the OS online processor count. These are scheduling slots; other host applications can still use the machine.

Growth makes new slices eligible for queued requests in the inventory transaction. On shrink, the broker stops allocating missing CPUs. A live lease containing a removed slice enters closure, and the broker retains its claims until outstanding work and owner acknowledgements drain. An exact-slice waiter can resume when that CPU returns. A lender disconnect leaves the last reported inventory in place. Detection runs between worker sweeps and does not provide a heartbeat or lease expiry.

```mermaid
flowchart TB
    Scan["Lender reads allowed logical CPUs"] --> Report["Report CPU IDs with inventory revision"]
    Report --> Apply["Broker validates revision and updates eligible slices"]
    Apply --> Add["New slots can satisfy the queue"]
    Apply --> Remove["Missing slots stop accepting new leases"]
    Remove --> Closing["Affected active leases enter closing"]
    Closing --> Drain["Outstanding work and lender acknowledgements drain"]
    Drain --> Release["Claims released"]
    Add --> Workers["Lender starts lanes for runnable work"]
```

Upgrade all direct database clients before enabling dynamic inventories. The first new broker transaction migrates an existing v2 database to v3 and preserves existing leases. Existing static inventories keep their configured capacities. For dynamic lending, initialize a new inventory containing an `autocpu` entry.

### One CPU lender, independent borrowers

Alice and Bob can request the same pool under their personal principals. Each request gets its own handle and its own exclusive slice. The inventory in `examples/personal-cpus.conf` gives both users permission on both slices of East. It defines no borrower group.

```mermaid
flowchart TB
    Alice["Alice's personal lease"] -->|"Exclusive claim"| First
    Bob["Bob's personal lease"] -->|"Exclusive claim"| Second
    Waiter["Another eligible request"] -->|"Waits while both slices are charged"| Pool
    subgraph East["East lender"]
        Pool["CPU pool with capacity 2"]
        Pool --> First["First logical CPU"]
        Pool --> Second["Second logical CPU"]
    end
```

| Request selector | What the broker reserves |
|---|---|
| `any@east-cores` | One permitted, available slice in inventory order. If every eligible slice is busy, the request waits. Each scheduler pass rechecks availability. |
| `east.first` | That specific slice, subject to its permit and all capacity limits. |
| `@east-cores` | The entire named bundle in one transaction. Every slice must be permitted and available. |

On the Linux lender, choose two distinct logical CPU IDs from the owner process's allowed set. For example, run `python3 -c 'import os; print(sorted(os.sched_getaffinity(0)))'` in the same service environment. Put the IDs in the final column of the two `cpu` lines in a copy of the example inventory. Each line has the form `cpu ATOM OWNER PRIMARY_POOL COST LINUX_CPU_ID`. The Linux worker sizes its affinity mask to the running kernel. To dedicate separate physical cores on a machine with simultaneous multithreading, select IDs on different physical cores and account for their sibling threads in the host configuration.

Initialize a fresh database with the configured inventory. Send the following commands through the two authenticated borrower sessions.

| Session | Command |
|---|---|
| Alice | `submit a1 u.Alice task any@east-cores -` |
| Bob | `submit b1 u.Bob task any@east-cores -` |

Each active response contains a different handle. Use each borrower's own handle with `dot` or `run`. Run two owner loops on East with different lane files to service independent jobs concurrently. Each single-threaded worker sets and checks its Linux affinity mask before executing. A third request waits while both slices are leased. Release requires the owner's drain acknowledgement.

Use one owner identity per physical lender. On a pinned lender every worker atom needs a binding, and CPU IDs must be unique within that lender. Other lenders may use ordinary unpinned atoms. Host processes outside the broker still follow host scheduling policy. Whole-host exclusivity requires the operator to keep other workloads off the reserved CPUs. [Linux CPU affinity](https://man7.org/linux/man-pages/man2/sched_setaffinity.2.html)

The macOS owner supports logical reservations. A pinned assignment on an unsupported owner, or one outside the Linux adapter's allowed mask, fails before computation. The owner reports the failed ticket, the job enters closing, and the next successful owner poll can acknowledge drain. If an owner loop stopped on the placement error, restart it with the same lane file to drain. Upgrade the broker and owner binaries before enabling CPU bindings. Existing unpinned inventories and pending tickets migrate with their original semantics.

### Shared pools across owners

For example, append the following lines to a copy of the example inventory before initializing a fresh database.

~~~text
pool fabric 2
charge east.gpu.b fabric 1
charge west.cpu.c fabric 2
~~~

East and West keep their existing primary charges. Each atom fits alone. Together they require three fabric units, so submitting `@lab-pair` against this inventory fails immediately. If two separate jobs request those atoms, the second waits until the first releases its claims. East's other slice, `east.gpu.a`, can still run while the first job is draining if its primary pool has room. Set the fabric capacity to three to admit the full pair.

```mermaid
flowchart TB
    Bundle["Two-slice bundle request"] --> East["east.gpu.b"]
    Bundle --> West["west.cpu.c"]
    East -->|"1 unit"| EP["East primary pool"]
    West -->|"1 unit"| WP["West primary pool"]
    East -->|"1 extra unit"| Fabric["Shared fabric pool"]
    West -->|"2 extra units"| Fabric
    Fabric --> Demand{"3 units required for this bundle"}
    Demand -->|"Capacity 2"| Deny["Reject bundle"]
    Demand -->|"Capacity 3 and all claims free"| Grant["Grant both slices atomically"]
```

Existing databases upgrade in the first successful gateway, local owner or revocation transaction. The upgrade preserves original charges, handles and in-flight tickets. Upgrade every binary with direct database access before using a multi-pool inventory. An older allocator understands only primary charges. Unpinned remote assignments retain their existing wire format.

### Isolation boundaries and permitted IPC

| Boundary | Enforcement in this implementation | Communication that stays available |
|---|---|---|
| Remote identity and local administration | Fixed SSH gateway command selects the principal. Direct database and local CLI access assume a trusted operator. | A user or owner sends framed commands to its own gateway. |
| Actor and sponsor | The broker checks role and sponsor when accepting commands. Removing a group member starts closure of active group leases. | Other members can share an authorized attempt. Personal leases continue. |
| Attempt and retry | Fresh handle on admission, stable request key per actor, one operation per attempt, and a ticket bound to owner and lane. | A lost reply can be retried under the recorded identity and payload. |
| Device slice and shared pool | Admission checks exclusive atoms and sums demand per pool in one SQLite write transaction. Active and closing leases retain every charge. | Disjoint work can proceed when capacity and queue order permit. |
| Owner and worker process | A private directory, resource limits, a retained lane lock and a result pipe separate built-in workers. Each worker runs as its owner service account. | The child returns a bounded scalar on its result pipe. |
| Cross-host task stage | An owner pulls only its assigned stage. The broker journals the intermediate accumulator. | The next owner receives the prior stage's result through its own poll. |
| Workflow and published output | A successor can reference predecessors under its sponsor. Successful closure publishes the value. Explicit result reads require inspect rights. | Successors receive published inputs and authorized readers can retrieve the result. |
| Disconnect, cancellation and reuse | Owner polls acknowledge quiescence. Outstanding tickets block release. A missing owner can delay the next grant indefinitely. | Completion and drain acknowledgements remain valid while new work on the closing lease stops. |
| Physical device, DMA and host OS | The sample runs trusted CPU kernels. GPU partitions, DMA isolation, physical bandwidth limits and confinement of user binaries remain deployment requirements. | A real adapter must report quiescence only after device activity has stopped and state is safe to reuse. |

### Retrying requests and handling failures

- Repeat an identical submit with the same actor and request key to obtain its current state. Reusing the key with another payload fails.
- One attempt accepts one operation. An identical retry with execute and inspect rights returns its recorded status. A second payload fails. Independent tasks can execute concurrently, including two disjoint slices on the same owner when it runs two lanes.
- A new request key can retry a cancelled task. The new attempt has a fresh handle and retains the same named predecessors. Parent tasks must exist before their children are submitted. This ordering and immutable dependency list prevent cycles.
- Keep each owner lane file across restarts in a private directory. A restarted adapter polls with the same lane ID. An outstanding assignment is recovered and the deterministic, side-effect-free kernel can be recomputed. If the completion already committed, the adapter sees the next assignment or an idle reply. An identical repeated completion is harmless.
- A disconnected owner leaves closing allocations charged. Losing a lane file with an outstanding ticket requires operator reconciliation. Elapsed time cannot establish quiescence. Use durable local storage for the broker database and lane files.
- The scheduler considers ready attempts in ticket order. An older eligible request reserves its place on conflicting atoms and pool capacity during that scheduling pass. A blocked dependency reserves nothing. The limits are 128 unfinished attempts per sponsor, 64 atoms and 64 predecessors per attempt, 512 vector entries, 7,000 combined vector-text bytes, and 8,192 bytes per request frame.

## Running owners on separate systems

Use one broker host and one or more owner hosts. Build `borrow` on each platform. Keep the database on the broker's local disk and grant database access only to its dedicated service account and trusted administrators. Local `gateway DB PRINCIPAL` is an internal entry point. Anyone with direct database access is trusted as the broker.

On an already provisioned SSH server, bind each user's or owner's public key to a fixed gateway command in the broker service account's authorized keys. These are templates. Replace paths and key placeholders for the deployment.

```text
restrict,command="/opt/devicebroker/borrow gateway /srv/devicebroker/lab.db user/Alice" ssh-ed25519 <alice-public-key>
restrict,command="/opt/devicebroker/borrow gateway /srv/devicebroker/lab.db user/Bob" ssh-ed25519 <bob-public-key>
restrict,command="/opt/devicebroker/borrow gateway /srv/devicebroker/lab.db owner/east" ssh-ed25519 <east-owner-public-key>
restrict,command="/opt/devicebroker/borrow gateway /srv/devicebroker/lab.db owner/west" ssh-ed25519 <west-owner-public-key>
```

Use a distinct key for each principal. Give the broker service account only restricted access paths. Keep the command, inventory and binary under administrator control. A borrower sends only command data on standard input. The fixed server command selects the authenticated principal. Never expose the local identity argument as a client-selected network parameter.

Configure SSH aliases on each client with its assigned identity, the broker service account, host name and verified host key. For the transcript below, use aliases `borrow-alice`, `borrow-east` and `borrow-west`. Create each owner lane's private parent directory before starting it.

```sh
# On East, from a private service directory
while ./borrow owner-once east.lane ssh borrow-east; do sleep 1; done

# On West, from its private service directory
while ./borrow owner-once west.lane ssh borrow-west; do sleep 1; done

# On Alice's computer, define the gateway and submit
alice() { printf '%s\n' "$*" | ssh -T -oBatchMode=yes -oStrictHostKeyChecking=yes borrow-alice; }
alice submit r1 g.Lab product @lab-pair -
alice status g.Lab product
# Copy the handle from the active reply and set LEASE to that value.
alice dot "$LEASE" op1 1,2,3,4 5,6,7,8
# Once both stages finish, seal. An early seal reports "work incomplete".
alice seal "$LEASE"
alice result g.Lab product
```

After a transient connection failure, restart the owner loop with the same lane file. For concurrent jobs on one owner, run extra loops with distinct private lane files. Connect only the broker to the database. Neither owner needs access to its peer's credentials or filesystem.

## Scope and verification

The allocator implements the specification's **single logical manager**. Configured dynamic CPU pools follow owner reports. Other inventory entries are static between initializations. Independent-owner two-phase commit, arbitrary device repartitioning, lease expiry, replicated decisions and direct high-volume peer streams require additional implementation. The dot product pipelines ordered partial sums through the journal. Its observed result verifies cross-stage data flow, without establishing a throughput claim.

The East/West GPU and CPU labels denote software entitlements in this version. The application enforces who can schedule its built-in CPU workers. Physical GPU partitions, DMA fencing, memory or network bandwidth guarantees, and device resets need device-specific enforcement. Private directories and resource limits provide process separation for these trusted kernels. Running borrower-supplied binaries requires a separate OS sandbox or VM and a corresponding device adapter. The database retains completed records for replay and has no automated retention policy.

### Security for a deployment

- Run the broker under a dedicated unprivileged account. Keep the database, SSH
  keys, and lane files under that account or the appropriate lender account.
  Verify broker host keys and assign each peer a restricted SSH key.
- Treat the operator launch link as a credential. It grants the dashboard's
  inventory and operator access until the console restarts. Use the HTTPS
  origin for remote dashboard access.
- The console uses loopback binding, a bounded request pool, socket timeouts,
  request size limits, and strict Host, Origin, and operator-token checks.
  The dashboard's content security policy permits only its bundled scripts.
- Trust authenticated lenders to report their work accurately. The broker
  checks ticket ownership and lease state, and accepts a lender's reported
  kernel result. Resource lending currently supports the bundled kernels.

### Build and verify a Python distribution

```sh
python -m pip install build twine
python -m build --outdir package-dist
python -m twine check --strict package-dist/*
make test test-web
```

Linux wheels built on a standard GitHub runner target that runner's Linux ABI.
A PyPI Linux wheel distribution needs an appropriate manylinux build and
repair step. The source distribution builds against the target system's
SQLite library.

| Verification | What is exercised |
|---|---|
| `borrow check` | Independent C++ translation of the supplied Python state machine. Checks 294 reachable states, 882 labelled transitions, the example's positive concurrency/drain witnesses and its forbidden overlap. |
| `make test` | The original eleven integration scenarios use real C++ processes and temporary on-disk databases. They cover gang exclusion, revocation during work, DAG publication, 12 concurrent submitters, capacity and ACL checks, numerical kernels, transport framing, retry after cancellation, cross-host shared pool contention, inventory validation, recovery of a legacy ticket, and admission after withdrawal. |
| `tests/personal.py` (included in `make test`) | Personal leases, racing selectors, role and result isolation, binding tickets, and CPU availability. The positive placement test runs on Linux when two allowed logical CPUs are available. |
| `make demo` | Three narrated scenarios, including the two-owner dot product returning 70. |
| SSH deployment | The automated transport test replaces the external SSH executable with a local gateway adapter. It checks pipe framing, command arguments and replies. Actual SSH authentication and multi-machine execution require provisioned hosts. |

### Source map

- `src/broker.cpp` implements the schema, admission, rights, dependency journal and owner protocol.
- `src/owner.cpp` implements the owner adapter, SSH transport and worker kernels.
- `src/main.cpp` implements the CLI and transaction boundary.
- `src/check.cpp` contains the bounded reference model.
- `tests/scenarios.py` drives the executable and validates outputs and state transitions.

The project inputs were **Device_Borrowing_Pi_Calculus(1).md**, **check_device_protocol(1).py** and the project’s isolation design. Platform references are the [OpenSSH authorized keys documentation](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT) and [SQLite transaction semantics](https://sqlite.org/lang_transaction.html).
