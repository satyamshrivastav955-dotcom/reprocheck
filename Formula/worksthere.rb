class Worksthere < Formula
  desc "Check whether a project works on somebody else's computer"
  homepage "https://github.com/satyamshrivastav955-dotcom/worksthere"
  version "1.0.0"
  license "MIT"

  on_macos do
    on_arm do
      url "https://github.com/satyamshrivastav955-dotcom/worksthere/releases/download/v1.0.0/worksthere-macos-arm64"
      sha256 "8f8e6a724ca7131fb20a2cb7855b1c78e4ddeb821bef5d1c5caf38c9de469de4"
    end
    on_intel do
      url "https://github.com/satyamshrivastav955-dotcom/worksthere/releases/download/v1.0.0/worksthere-macos-x64"
      sha256 "2bfb37b03baa6b4c56461bf72a00ba4a9b1ae850b6213dac058996a71fa0c814"
    end
  end

  on_linux do
    on_arm do
      url "https://github.com/satyamshrivastav955-dotcom/worksthere/releases/download/v1.0.0/worksthere-linux-arm64"
      sha256 "b12aedbe4b2c1615f0810d2782d0faf568cfc6b3440d72af982d2556f5245c5d"
    end
    on_intel do
      url "https://github.com/satyamshrivastav955-dotcom/worksthere/releases/download/v1.0.0/worksthere-linux-x64"
      sha256 "8243e231392ffa606b25331962739eae55331b5ad4636acd8a9e80ded022ca09"
    end
  end

  def install
    bin.install Dir["worksthere-*"].first => "worksthere"
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/worksthere --version")
  end
end
