import { bump, type Amount } from '@helper';

export class Worker {
    run(value: Amount) { return bump(value); }
}

export class Other {
    run(value: Amount) { return value; }
}
