from .helper import bump


class Base:
    pass


class Worker(Base):
    def run(self, value):
        return bump(value)


class Other:
    def run(self, value):
        return value
