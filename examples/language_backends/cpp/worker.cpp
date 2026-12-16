#include "worker.hpp"

int Worker::run(int value) { return value + 1; }
double Worker::run(double value) { return value + 0.5; }
int call_worker(Worker &worker) { return worker.run(1); }
