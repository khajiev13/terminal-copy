class TerminalCopy < Formula
  include Language::Python::Virtualenv

  desc "Share source files by name and copy them into the desktop clipboard"
  homepage "https://terminal-copy.labtutor.app"
  url "https://terminal-copy.labtutor.app/releases/terminal_copy-0.1.2-py3-none-any.whl", using: :nounzip
  version "0.1.2"
  sha256 "8ab6f73925b8340962671cd5c7994bf7605acb036b4ddd4ea0149a171e05cc69"

  depends_on "python@3.14"

  def install
    venv = virtualenv_create(libexec, "python3.14")
    venv.pip_install_and_link(buildpath.glob("*.whl").fetch(0))
  end

  test do
    assert_match "usage:", shell_output("#{bin}/pushtext --help")
    assert_match "usage:", shell_output("#{bin}/pulltext --help")
  end
end
