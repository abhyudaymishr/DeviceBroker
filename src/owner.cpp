#include "borrow.hpp"
#include <cerrno>
#include <climits>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <iomanip>
#ifdef __linux__
#include <sched.h>
#endif
#include <sys/file.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
struct File {
    int fd;
    explicit File(int value) : fd(value) {
        require(fd >= 0, "cannot open file or pipe");
    }
    ~File() {
        if (fd >= 0)
            close(fd);
    }
    File(const File &) = delete;
};
void send_all(int fd, const Str &data) {
    size_t sent = 0;
    while (sent < data.size()) {
        auto n = write(fd, data.data() + sent, data.size() - sent);
        if (n < 0 && errno == EINTR)
            continue;
        require(n > 0, "write failed");
        sent += static_cast<size_t>(n);
    }
}
Str receive(int fd) {
    Str data;
    char bytes[256];
    for (;;) {
        auto n = read(fd, bytes, sizeof(bytes));
        if (n < 0 && errno == EINTR)
            continue;
        require(n >= 0, "read failed");
        if (!n)
            return data;
        require(data.size() + static_cast<size_t>(n) <= 8192, "reply too long");
        data.append(bytes, static_cast<size_t>(n));
    }
}
void joined(pid_t child) {
    int status;
    pid_t result;
    do {
        result = waitpid(child, &status, 0);
    } while (result < 0 && errno == EINTR);
    require(result == child && WIFEXITED(status) && WEXITSTATUS(status) == 0, "child process failed");
}
Str lane_identity(int fd) {
    struct stat st{};
    require(fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_uid == geteuid() &&
                (st.st_mode & 0077) == 0 && st.st_nlink == 1,
            "lane requires a private regular file");
    require(flock(fd, LOCK_EX | LOCK_NB) == 0, "lane already in use");
    Str id = receive(fd);
    if (id.empty()) {
        File random(open("/dev/urandom", O_RDONLY));
        unsigned char bytes[16];
        require(read(random.fd, bytes, sizeof(bytes)) == sizeof(bytes), "entropy unavailable");
        std::ostringstream hex;
        for (unsigned char b : bytes)
            hex << std::hex << std::setfill('0') << std::setw(2) << static_cast<unsigned>(b);
        id = hex.str();
        send_all(fd, id);
        require(fsync(fd) == 0, "cannot persist lane");
    }
    require(id.size() == 32 && id.find_first_not_of("0123456789abcdef") == Str::npos,
            "invalid lane file");
    return id;
}
Str owner_message(const Row &args, const Str &line) {
    if (args[2] == "local") {
        Database db(args[3]);
        db.run("PRAGMA synchronous=FULL");
        db.run("BEGIN IMMEDIATE");
        ensure_pool_schema(db);
        Str reply = request(db, "owner/" + args[4], words(line));
        db.run("COMMIT");
        return reply;
    }
    int input[2], output[2];
    require(pipe(input) == 0 && pipe(output) == 0, "cannot allocate SSH pipes");
    pid_t child = fork();
    require(child >= 0, "cannot fork SSH");
    if (child == 0) {
        if (dup2(input[0], 0) < 0 || dup2(output[1], 1) < 0)
            _exit(125);
        close(input[0]);
        close(input[1]);
        close(output[0]);
        close(output[1]);
        execlp("ssh", "ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
               "-oClearAllForwardings=yes", "--", args[3].c_str(), static_cast<char *>(nullptr));
        _exit(127);
    }
    close(input[0]);
    close(output[1]);
    File reply(output[0]);
    try {
        File channel(input[1]);
        send_all(channel.fd, line + "\n");
    } catch (...) {
        joined(child);
        throw;
    }
    Str response = receive(reply.fd);
    joined(child);
    if (!response.empty() && response.back() == '\n')
        response.pop_back();
    return response;
}
void limit(int resource, rlim_t value) {
    struct rlimit maximum{};
    if (getrlimit(resource, &maximum) != 0)
        _exit(125);
    struct rlimit r{std::min(value, maximum.rlim_max), std::min(value, maximum.rlim_max)};
    if (setrlimit(resource, &r) != 0)
        _exit(125);
}
// Restrict the child before the kernel starts. Respect a narrower affinity mask
// inherited from the service manager even when the OS would allow widening it.
bool bind_cpu(int cpu) {
#ifdef __linux__
    // Size the affinity mask to the kernel, including sparse/high CPU IDs.
    for (int bits = CPU_SETSIZE; bits <= INT_MAX / 2; bits *= 2) {
        auto size = CPU_ALLOC_SIZE(bits);
        auto mask = CPU_ALLOC(bits);
        if (!mask) return false;
        CPU_ZERO_S(size, mask);
        if (sched_getaffinity(0, size, mask) != 0) {
            bool retry = errno == EINVAL;
            CPU_FREE(mask);
            if (retry) continue;
            return false;
        }
        bool allowed = cpu < bits && CPU_ISSET_S(cpu, size, mask);
        if (allowed) {
            CPU_ZERO_S(size, mask);
            CPU_SET_S(cpu, size, mask);
            allowed = sched_setaffinity(0, size, mask) == 0 &&
                      sched_getaffinity(0, size, mask) == 0 &&
                      CPU_COUNT_S(size, mask) == 1 && CPU_ISSET_S(cpu, size, mask);
        }
        CPU_FREE(mask);
        return allowed;
    }
    return false;
#else
    (void)cpu;
    return false;
#endif
}
// Only this compiled kernel runs in the child. Its result travels on a dedicated
// pipe. The inherited lane lock prevents recovery racing an orphaned child.
Str execute(const Row &work, int lane, int cpu) {
    const Str &atom = work.at(2);
    uint64_t input = number(work.at(3), modulus - 1);
    std::vector<std::pair<uint64_t, uint64_t>> elements;
    if (work[0] == "dot") {
        Row xs = split(work[4]), ys = split(work[5]);
        require(xs.size() == ys.size() && xs.size() <= 512, "invalid vector chunk");
        if (work[4] != "-" || work[5] != "-")
            for (size_t i = 0; i < xs.size(); i++)
                elements.emplace_back(number(xs[i], modulus - 1), number(ys[i], modulus - 1));
    }
    require(identifier(atom), "invalid work atom");
    char directory[] = "/tmp/deviceborrow-XXXXXX";
    require(mkdtemp(directory) != nullptr, "cannot create attempt working directory");
    struct Cleanup {
        char *path;
        ~Cleanup() {
            rmdir(path);
        }
    } cleanup{directory};
    int pipefd[2];
    require(pipe(pipefd) == 0, "cannot create result pipe");
    pid_t child = fork();
    require(child >= 0, "cannot fork worker");
    if (child == 0) {
        if (chdir(directory) != 0 || dup2(pipefd[1], 1) < 0 || dup2(lane, 3) < 0)
            _exit(125);
        close(0);
        close(2);
        long bound = sysconf(_SC_OPEN_MAX);
        if (bound < 0)
            _exit(125);
        for (long fd = 4; fd < bound; fd++)
            close(static_cast<int>(fd));
        limit(RLIMIT_CPU, 2);
        limit(RLIMIT_FSIZE, 0);
        limit(RLIMIT_CORE, 0);
        limit(RLIMIT_NOFILE, 4);
        if (cpu >= 0 && !bind_cpu(cpu)) {
            constexpr char message[] = "unavailable";
            _exit(write(1, message, sizeof(message) - 1) == sizeof(message) - 1 ? 0 : 1);
        }
        uint64_t v = input;
        if (work[0] == "dot") {
            for (const auto &element : elements)
                v = (v + element.first * element.second) % modulus;
        } else {
            for (unsigned char b : atom)
                v = (33 * v + b) % modulus;
        }
        char buffer[32];
        int length = std::snprintf(buffer, sizeof(buffer), "%llu", static_cast<unsigned long long>(v));
        _exit(write(1, buffer, length) == length ? 0 : 1);
    }
    close(pipefd[1]);
    File result(pipefd[0]);
    Str value = receive(result.fd);
    joined(child);
    if (value != "unavailable")
        number(value, modulus - 1);
    return value;
}
} // namespace

int owner_once(const Row &args) {
    require((args.size() == 5 && args[2] == "local") || (args.size() == 4 && args[2] == "ssh"),
            "invalid owner-once arguments");
    require(identifier(args.back()) && args.back()[0] != '-', "invalid owner or SSH alias");
    signal(SIGPIPE, SIG_IGN);
    File lock(open(args[1].c_str(), O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600));
    Str lane = lane_identity(lock.fd);
    Row work = words(owner_message(args, "take " + lane));
    if (work == Row{"idle"}) {
        std::cout << "idle\n";
        return 0;
    }
    int cpu = -1;
    if (work.size() >= 2 && work[0] == "pinned") {
        cpu = static_cast<int>(number(work[1], INT_MAX - 1));
        work.erase(work.begin(), work.begin() + 2);
    }
    bool fold = work.size() == 4 && work[0] == "work";
    bool dot = work.size() == 6 && work[0] == "dot";
    require((fold || dot) && identifier(work[1]), "invalid assignment");
    Str value = execute(work, lock.fd, cpu);
    if (value == "unavailable") {
        require(owner_message(args, "unavailable " + lane + " " + work[1]) == "ack",
                "CPU placement failure unconfirmed");
        throw std::runtime_error("cannot bind worker to logical CPU " + std::to_string(cpu) +
                                 "; attempt closing");
    }
    require(owner_message(args, "done " + lane + " " + work[1] + " " + value) == "ack",
            "completion unconfirmed");
    std::cout << "completed " << work[2] << "\n";
    return 0;
}
