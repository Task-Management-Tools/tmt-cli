#include "accumulate.h"

#include <chrono>
#include <thread>

using namespace std::chrono_literals;

namespace
{
    int shared_cnt = 0;
}

auto now()
{
    timespec ts;
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts);
    return std::chrono::nanoseconds(ts.tv_sec * 1'000'000'000 + ts.tv_nsec);
}

int accumulateA(int n)
{
    auto prev = now();
    while (now() - prev <= 300ms);
    return shared_cnt += n;
}

int accumulateB(int n)
{
    auto prev = now();
    while (now() - prev <= 300ms);
    return shared_cnt += n;
}
