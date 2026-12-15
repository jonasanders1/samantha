// Samantha.app launcher (formerly Samantha.app). Starts `python -m samantha.menubar` as a child process.
//
// Spawning a child (instead of exec) keeps Samantha.app as the "responsible"
// process, so macOS asks for Microphone, Accessibility and Automation in the
// name of Samantha (not Terminal or Python) and remembers the answers.
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef SAMANTHA_ROOT
#error "build with -DSAMANTHA_ROOT=\"/path/to/samantha\""
#endif

extern char **environ;
static pid_t child = 0;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

int main(void) {
    const char *root = SAMANTHA_ROOT;
    char python[2048], logpath[2048];
    snprintf(python, sizeof python, "%s/.venv/bin/python", root);
    snprintf(logpath, sizeof logpath, "%s/logs/samantha.log", root);
    if (chdir(root) != 0) { perror("chdir"); return 1; }
    setenv("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", 1);
    setenv("PYTHONUNBUFFERED", "1", 1);

    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    int fd = open(logpath, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd >= 0) {
        posix_spawn_file_actions_adddup2(&fa, fd, STDOUT_FILENO);
        posix_spawn_file_actions_adddup2(&fa, fd, STDERR_FILENO);
    }
    char *argv[] = {python, "-m", "samantha.menubar", NULL};
    signal(SIGTERM, forward);
    signal(SIGINT, forward);
    signal(SIGHUP, forward);
    int err = posix_spawn(&child, python, &fa, NULL, argv, environ);
    if (err != 0) { fprintf(stderr, "Samantha: cannot start %s (error %d)\n", python, err); return 1; }
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {}
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
