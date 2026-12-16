import { bump } from './helper.js';

export class Worker {
    run(value) {
        // bump is mentioned here without a call.
        return bump(value);
    }
}

export class Other {
    run(value) { return value; }
}

export function invoke(callback) { return callback(); }
