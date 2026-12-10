{
  description = "Configurable multi-agent Zellij grid with live color-coding, floating mission control, and 1-3 word task titles";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      systems = [
        "aarch64-darwin"
        "x86_64-darwin"
        "aarch64-linux"
        "x86_64-linux"
      ];
      forAllSystems = f:
        nixpkgs.lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));
    in
    {
      packages = forAllSystems (pkgs:
        let
          mogmux = pkgs.python3Packages.buildPythonApplication {
            pname = "mogmux";
            version = "0.6.0";
            pyproject = true;

            src = self;

            build-system = [ pkgs.python3Packages.setuptools ];

            nativeBuildInputs = [ pkgs.installShellFiles ];

            makeWrapperArgs = [
              "--prefix"
              "PATH"
              ":"
              (pkgs.lib.makeBinPath [ pkgs.zellij ])
            ];

            nativeCheckInputs = [
              pkgs.python3Packages.unittestCheckHook
              pkgs.git
            ];

            preCheck = ''
              export MOGMUX_STATE_DIR="$(mktemp -d)"
            '';

            unittestFlags = [
              "-s"
              "tests"
            ];

            pythonImportsCheck = [ "mogmux" ];

            postInstall = pkgs.lib.optionalString
              (pkgs.stdenv.buildPlatform.canExecute pkgs.stdenv.hostPlatform) ''
              installShellCompletion --cmd mog \
                --zsh <($out/bin/mog completion zsh)
            '';

            meta = with pkgs.lib; {
              description = "Configurable multi-agent Zellij workspace with live task titles and floating mission control";
              homepage = "https://github.com/jcpsimmons/mogmux";
              license = licenses.mit;
              mainProgram = "mog";
              platforms = platforms.unix;
            };
          };
        in
        {
          inherit mogmux;
          default = mogmux;
        });

      apps = forAllSystems (pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.default}/bin/mog";
          meta.description = "Launch or manage the mogmux multi-agent Zellij grid";
        };
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = [
            pkgs.python3
            pkgs.zellij
          ];
        };
      });
    };
}
