require_relative 'helper'

module Example
  class Worker
    def run(value)
      Helper.bump(value)
    end

    def unresolved(receiver, value)
      receiver.bump(value)
      Missing.bump(value)
    end
  end

  class Other
    def run(value)
      value
    end
  end
end
