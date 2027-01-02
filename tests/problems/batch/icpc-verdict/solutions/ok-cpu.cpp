#include <chrono>
#include <iostream>
#include <time.h>
using namespace std::chrono_literals;

auto now()
{
    timespec ts;
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts);
    return std::chrono::nanoseconds(ts.tv_sec * 1'000'000'000 + ts.tv_nsec);
}

int main()
{
    auto start = now();
    while (now() - start <= 200ms);
    std::cout << "answer\n";
}
