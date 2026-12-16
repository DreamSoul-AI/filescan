mod helper;

pub struct Worker;
pub struct Other;

impl Worker {
    pub fn run(&self, value: i32) -> i32 { helper::bump(value) }
}

impl Other {
    pub fn run(&self, value: i32) -> i32 { value }
}
