#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define die(...)                      \
    do                                \
    {                                 \
        fprintf(stderr, __VA_ARGS__); \
        exit(EXIT_FAILURE);           \
    } while (0)

#define die_call(s) die("%s:%d %s: %s", __FILE__, __LINE__, s, strerror(errno))

#ifdef __linux__
#define TMT_LINUX 1
#define TMT_KIB_PER_RUSAGE 1
#elif defined(__APPLE__)
#define TMT_LINUX 0
#define TMT_KIB_PER_RUSAGE 1024
#else
#error "Unsupported platform"
#endif

#if (TMT_LINUX == 1)
#include <sys/syscall.h>
#include <linux/sched.h>
#define syscall_clone(...) syscall(SYS_clone, __VA_ARGS__)
#else
#define syscall_clone(...) 1
#endif

/* Reject negative numbers */
static long strtol_checked(const char *str, const char *fail_msg)
{
    char *end;
    errno = 0;
    long val = strtol(str, &end, 10);
    if (end != str + strlen(str) || errno || val < 0)
        die("%s", fail_msg);
    return val;
}

static int strtofd_checked(const char *str, int flags, const char *fail_msg)
{
    int fd;
    if (str[0] == '/') /* path */
    {
        fd = open(str, flags, 0644);
        if (fd == -1)
            die_call("open");
    }
    else /* fd */
    {
        long val = strtol_checked(str, fail_msg);
        if (val <= 2 || val > INT_MAX)
            die("%s", fail_msg);
        fd = (int)val;
        /* In practice this should not happen but just for sanity check.  Also probes
           whether the FD is valid at all.  */
        if (fcntl(fd, F_SETFD, 0) == -1)
            die_call("fcntl");
        if (fcntl(fd, F_SETFL, flags) == -1)
            die_call("fcntl");
    }
    return fd;
}

extern char **environ;

int main(int argc, char *argv[])
{
    /* parsing arguments */
    long time_lim_ms = 1;
    long memory_lim_mib = -1;
    long output_lim_mib = -1;

    int stdin_fd = -1;
    int stdout_fd = -1;
    int stderr_fd = -1;

    int idx = 1;
    for (; idx < argc; idx++)
    {
        if (argv[idx][1])
            die("argv %d: options must be single character", idx);
        char opt = argv[idx][0];

        if (opt == '-')
            break;

        /* Time limit, in ms */
        if (opt == 't')
            time_lim_ms = strtol_checked(argv[++idx], "invalid time limit");
        /* Memory limit, in MiB */
        else if (opt == 'm')
            memory_lim_mib = strtol_checked(argv[++idx], "invalid memory limit");
        /* Output limit, in MiB */
        else if (opt == 'f')
            output_lim_mib = strtol_checked(argv[++idx], "invalid output limit");
        /* stdin redirection */
        else if (opt == 'i')
            stdin_fd = strtofd_checked(argv[++idx], O_RDONLY,
                                       "stdin fd must > 2");
        /* stdout redirection */
        else if (opt == 'o')
            stdout_fd = strtofd_checked(argv[++idx], O_WRONLY | O_TRUNC | O_CREAT,
                                        "stdout fd must > 2");
        /* stderr redirection */
        else if (opt == 'e')
            stderr_fd = strtofd_checked(argv[++idx], O_WRONLY | O_TRUNC | O_CREAT,
                                        "stderr fd must > 2");
        /* disable SIGPIPE; we can do it here since it survives across fork + exec */
        else if (opt == 'p')
            signal(SIGPIPE, SIG_IGN);
        else
            die("argv %d: unknown option %c", idx, opt);
    }
    if (idx >= argc - 1)
        die("no valid executable part");

    /* Disable core dump.  This doesn't work for apport on Ubuntu and has to be disabled
       by the user.  */
    if (setrlimit(RLIMIT_CORE, &(struct rlimit){0, 0}) == -1)
        die_call("setrlimit");

    /* We want to set the stack at least as big as the memory limit, but technically
       this is not correct in CMS and DOMjudge (since both enforce RSS instead of VSS).
       In practice this barely matters (since stack is almost always the full RSS) so we
       keep this until we have a better solution (e.g., cgroups on Linux).  On MacOS
       this is set through the binary instead so we don't touch this.  */
    if (TMT_LINUX)
    {
        struct rlimit lim;
        if (memory_lim_mib != -1)
            lim.rlim_cur = lim.rlim_max = memory_lim_mib * 1024 * 1024;
        else
        {
            if (getrlimit(RLIMIT_STACK, &lim) == -1)
                die_call("getrlimit");
            lim.rlim_cur = lim.rlim_max;
        }
        if (setrlimit(RLIMIT_STACK, &lim) == -1)
            die_call("setrlimit");
    }
    {
        struct rlimit lim;
        if (output_lim_mib != -1)
            lim.rlim_cur = lim.rlim_max = output_lim_mib * 1024 * 1024;
        else
        {
            if (getrlimit(RLIMIT_FSIZE, &lim) == -1)
                die_call("getrlimit");
            lim.rlim_cur = lim.rlim_max;
        }
        if (setrlimit(RLIMIT_FSIZE, &lim) == -1)
            die_call("setrlimit");
    }

    /* Block these signals:
       SIGINT: Python can kill this runner (KeyboardInterrupt)
       SIGCHLD: the child finishes (not reliable on macOS, see below)
       SIGALRM: for wall clock timer */
    sigset_t sigset, old;
    if (sigemptyset(&sigset) == -1)
        die_call("sigemptyset");
    if (sigaddset(&sigset, SIGCHLD) == -1)
        die_call("sigaddset");
    if (sigaddset(&sigset, SIGINT) == -1)
        die_call("sigaddset");
    if (sigaddset(&sigset, SIGALRM) == -1)
        die_call("sigaddset");
    if (sigprocmask(SIG_BLOCK, &sigset, &old) == -1)
        die_call("sigprocmask");

    pid_t pid;
    long init_rss;
    /* On Linux we use fork + exec since posix_spawn is not a system call and we need
       to measure rusage.  */
    if (TMT_LINUX)
    {
        /* Pipe for reporting post-fork rusage and execve failure.  */
        struct shared
        {
            struct rusage usage;
            int execve_err;
        } *s;
        if ((s = mmap(NULL, sizeof(*s),
                      PROT_READ | PROT_WRITE,
                      MAP_SHARED | MAP_ANONYMOUS, -1, 0)) == NULL)
            die_call("mmap");
        s->execve_err = 0;

#if defined(__i386__) || defined(__x86_64__) || defined(__arm__) || defined(__aarch64__)
        pid = syscall_clone(SIGCHLD | CLONE_VFORK, NULL, NULL, 0, NULL);
#else
#error "Unknown architecture for SYS_clone interface"
#endif
        if (pid == -1)
            die_call("clone");

        /* Child */
        if (pid == 0)
        {
            sigprocmask(SIG_SETMASK, &old, NULL);

            /* In rare cases the FDs can be duplicates, so dup then close.  */
            if (stdin_fd != -1)
                dup2(stdin_fd, 0);
            if (stdout_fd != -1)
                dup2(stdout_fd, 1);
            if (stderr_fd != -1)
                dup2(stderr_fd, 2);
            close(stdin_fd);
            close(stdout_fd);
            close(stderr_fd);

            getrusage(RUSAGE_SELF, &(s->usage));
            execve(argv[idx + 1], argv + (idx + 1), environ);
            s->execve_err = errno;
            _exit(EXIT_FAILURE);
        }

        /* Parent.  */
        init_rss = s->usage.ru_maxrss;
        switch (s->execve_err)
        {
        case 0:
            break;
        case EACCES:
        case ENOENT:
        case ENOEXEC:
        case ENOMEM:
        case ENOTDIR:
            die("execve: %s (path: %s)", strerror(s->execve_err), argv[idx + 1]);
        default:
            die("execve: %s", strerror(s->execve_err));
        }

        if (munmap(s, sizeof(*s)))
            die_call("munmap");
    }
    /* On macOS we use posix_spawn.  */
    else
    {
        posix_spawn_file_actions_t act;
        posix_spawn_file_actions_init(&act);
        if (stdin_fd != -1)
            posix_spawn_file_actions_adddup2(&act, stdin_fd, 0);
        if (stdout_fd != -1)
            posix_spawn_file_actions_adddup2(&act, stdout_fd, 1);
        if (stderr_fd != -1)
            posix_spawn_file_actions_adddup2(&act, stderr_fd, 2);
        posix_spawn_file_actions_addclose(&act, stdin_fd);
        posix_spawn_file_actions_addclose(&act, stdout_fd);
        posix_spawn_file_actions_addclose(&act, stderr_fd);

        posix_spawnattr_t attr;
        posix_spawnattr_init(&attr);
        posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSIGMASK);
        posix_spawnattr_setsigmask(&attr, &old);
        int ret = posix_spawn(&pid,
                              argv[idx + 1], &act, &attr, argv + (idx + 1), environ);
        switch (ret)
        {
        case 0:
            break;
        case EACCES:
        case ENOENT:
        case ENOEXEC:
        case ENOMEM:
        case ENOTDIR:
            die("posix_spawn: %s (path: %s)", strerror(ret), argv[idx + 1]);
        default:
            die("posix_spawn: %s", strerror(ret));
        }
    }

    close(stdin_fd);
    close(stdout_fd);
    close(stderr_fd);

    int wstatus;
    struct timespec time_start, time_end;
    struct rusage usage;

    clock_gettime(CLOCK_MONOTONIC, &time_start);

    int killed = 0;
    /* On Linux we can do the happy way, one sigwait, then wait for the child.  */
    if (TMT_LINUX)
    {
        time_t sec = time_lim_ms / 1000;
        suseconds_t usec = time_lim_ms % 1000 * 1000;
        setitimer(ITIMER_REAL, &(struct itimerval){.it_value = {sec, usec}}, NULL);

        int sig = 0;
        sigwait(&sigset, &sig);
        if (sig == SIGINT || sig == SIGALRM)
        {
            kill(pid, SIGKILL);
            killed = 1;
        }
        wait(&wstatus);
    }
    /* On macOS SIGCHLD is not always reliable, so we need to poll instead.  */
    else
    {
        while (1)
        {
            /* 1 ms; if this becomes a performance problem, we can poll intensively
               near the start and deadline but sparsely in the middle.  */
            setitimer(ITIMER_REAL, &(struct itimerval){.it_value = {0, 1000}}, NULL);
            int sig = 0;
            sigwait(&sigset, &sig);

            clock_gettime(CLOCK_MONOTONIC, &time_end);
            long long wall_clock_us = (time_end.tv_sec - time_start.tv_sec) * 1000000ll
                                      + (time_end.tv_nsec - time_start.tv_nsec) / 1000;

            if (sig == SIGINT || wall_clock_us > time_lim_ms * 1000)
            {
                kill(pid, SIGKILL);
                killed = 1;
            }
            if (pid == waitpid(pid, &wstatus, WNOHANG))
                break;
        }
    }

    clock_gettime(CLOCK_MONOTONIC, &time_end);
    getrusage(RUSAGE_CHILDREN, &usage);

    long long wall_clock_us = (time_end.tv_sec - time_start.tv_sec) * 1000000ll
                              + (time_end.tv_nsec - time_start.tv_nsec) / 1000;
    long long cpu_clock_us = (usage.ru_utime.tv_sec + usage.ru_stime.tv_sec) * 1000000ll
                             + (usage.ru_utime.tv_usec + usage.ru_stime.tv_usec);
    long final_rss = usage.ru_maxrss;

    init_rss = (init_rss - 1) / TMT_KIB_PER_RUSAGE + 1;
    final_rss = (final_rss - 1) / TMT_KIB_PER_RUSAGE + 1;

    /* initial RSS, final RSS, cpu clock us, wall clock us,
       killed, exit code, exit signal */
    printf("%ld %ld %lld %lld %d %d %d\n",
           init_rss,
           final_rss,
           cpu_clock_us,
           wall_clock_us,
           killed,
           WIFEXITED(wstatus) ? WEXITSTATUS(wstatus) : 0,
           WIFSIGNALED(wstatus) ? WTERMSIG(wstatus) : 0);
    return 0;
}
